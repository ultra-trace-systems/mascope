"""The batch's isotope vetoes and its 13C carbon count: facts, no verdict.

A committed formula makes claims about its isotope lines that only a batch
can test over the spectra it stands in: how many carbons its 13C line counts,
which heavy lines must be there, how tall its M+2 region may be, and, on a
15N-labelled nitrate batch, how its 14N and 15N clusters sit together. The
reference engine reads these as its batch vetoes (peaky ``v0.11.0b1``,
``docs/EVIDENCE_LEVELS.md`` section 3.2 ``iso_veto`` and ``label_veto``,
section 4, and section 8's rule C fact; ``batch/iso_checks.py``,
``batch/label_twins.py``). This module is their pure half, written from that
description, with the reference's constants, over what Mascope's batch ledger
holds: one batch peak's members, sample by sample. Nothing here moves a tier
or a level: the identification level reads the facts (MAS-1634).

Rule C, the 13C carbon count
----------------------------

In each spectrum the parent's monoisotopic line and the peak 1.00336 Da / z
above it. A spectrum counts where the 13C line is predicted at a
signal-to-noise of :data:`C_MIN_SNR13` (the parent's own S/N times nC times the
13C share per carbon); the count needs :data:`C_NMIN` of them. The pooled
ratio of the two lines, by area (widened by ((m + 1) / m) ** 1.5 for the
peak's width) and by height, less the 17O share, over the 13C share per
carbon is a carbon count each, with a delta-method standard error
(:func:`read_carbon_count`). Both are divided by one plus the batch's bias,
the median relative misread over every testable heteroatom-free reading
(:func:`carbon_bias`). The reading *agrees* where the area count lies within
max(1.5, 0.25 nC, 3 se) of the ion's carbons, *contradicts* where area and
height both miss by more (the veto), and is *ambiguous* otherwise; a reading
whose +1 line 13C does not make half of, or a "too many" reading whose +1
slot is another reading's line in more than :data:`C_OCC_MAX` of the
spectra, is untestable (:func:`judge_carbon_count`). That bar is a veto's
and never a fact: the fact (section 8, step 2a) asks the stricter
max(1, 0.10 nC) of both readings, and carries the carbon range, every count
n' both readings place within max(1, 0.10 n') of n'.

REQ, a required line absent
---------------------------

An ion carrying bromine or chlorine must show its 81Br or 37Cl line, which
is always at least 0.32 of its parent, above the reference's 0.25; one
carrying sulfur or silicon (and no halogen) its 34S, 29Si or 30Si line
wherever that line carries half of the peak it falls in. The lines read are
one heavy atom's: a Br2 ion's 81Br2 line is not asked. A line is detectable in a spectrum
where the parent's S/N times its share, times how tall the batch shows the
element's lines (:func:`line_efficiency`), reaches the run's detection
threshold; it is absent where it is present in no more than
:data:`REQ_ABSENT_FRAC` of at least :data:`REQ_NMIN` detectable spectra
(:func:`read_required_line`). A TOF-class partition reads the halogen lines
alone, seen at :data:`REQ_TOF_SEEN_X` of their height in under
:data:`REQ_TOF_SEEN_MAX` of the spectra that test them, over at least
:data:`REQ_TOF_NMIN` of those and at least as many as the blended ones. A
spectrum whose line is not seen is *blended*, and tests nothing, where
another line within :data:`REQ_BLEND_FWHM` of its FWHM stands at least as
tall as the line is predicted, or the lines within :data:`REQ_SPLIT_FWHM`
of it sum to :data:`REQ_TOF_SEEN_X` of that (the reference's two blend guards,
``assignment/satellites.heavy_line_verdict``).

HIGH, a line too high
---------------------

At each heavy spacing (81Br, 37Cl, 34S, 30Si, 18O, 13C2) the line that
co-varies with the parent (r of log intensity at least :data:`HIGH_RMIN`
over at least :data:`HIGH_NMIN` spectra, present in :data:`HIGH_FRAC` of
them) at area and height ratios of at least :data:`HIGH_XEXP` times the
ion's expected M+2 and at least :data:`HIGH_FLOOR` is a line the formula
cannot make (:func:`read_line_too_high`). It is no such line where another
reading holds its slot, where it sits nearer a non-isotopic +2 alias than
the heavy spacing (Orbitrap), where it runs above expected +
:data:`HIGH_CAP`, or where no ion carrying the element the line implies fits
the parent's mass.

The label's refutations
-----------------------

On a 15N-labelled nitrate batch a neutral's cluster shows at two masses, the
labelled [X+^NO3]- and the 14N [X+NO3]- one unit down (``batch_checks``'s
twin). The 14N line also carries ambient 14N nitrate, so it is read against
the batch's own *cluster ratio* (:func:`cluster_ratio`): per spectrum, the
median 14N/15N of the clusters of CHO neutrals committed on the labelled
nitrate whose 14N line the reagent's impurity alone would show
(:func:`reference_ratios`), the pair under test left out. The 14N line is
refuted (:func:`read_label_line`) where the median of its 14N/15N over that
ratio runs above :data:`LABEL_RATIO_HI` (*excess*), where its 15N partner is
in no more than
:data:`PARTNER_ABSENT_SHARE` of its spectra (*absent*), or, on an Orbitrap,
where it is the 13C line's fixed shadow of the committed ion 8.1 mDa above
it (*shadow*, :func:`read_shadow`). The 15N reading without its 14N twin is
the twin's ``absent`` verdict (``batch_checks.read_twin``). A 14N line the
label shows is another ion's, *alien*, gives its neutral nothing: an absent,
shadow or untestable one, and an excess one whose partner is in fewer than
:data:`PARTNER_PRESENT_SHARE` of its spectra.

Where Mascope's batch differs from the reference's series, the constant says
so: a batch holds samples, not spectra, and the label's minimum of spectra
holding both lines is :data:`~diagnostic_isotopologues.MIN_JUDGED` where the
reference's cluster statistics ask fifty. So is a cluster reference's: its
two lines in :data:`~diagnostic_isotopologues.MIN_JUDGED` samples where the
reference asks a hundred spectra, and, for the reference's floor of 1000
counts on the 15N line, its impurity twin detectable in as many (the twin's
``judged``, ``batch_checks.read_twin``), a floor in the batch's own noise.

References: isotope masses and abundances, the IUPAC values as ``pyteomics``
carries them (Meija et al., Pure Appl. Chem. 2016, 88, 293); the 13C carbon
count, McLafferty & Turecek, Interpretation of Mass Spectra, 4th ed. 1993,
ch. 2; element signature lines as evidence, Kind & Fiehn, BMC Bioinformatics
2007, 8, 105 (rule 4); the delta-method standard error of a ratio, Kendall &
Stuart, The Advanced Theory of Statistics, vol. 1, 10.5.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from pyteomics.mass import nist_mass

from mascope_tools.composition.diagnostic_isotopologues import (
    MIN_JUDGED,
    DiagnosticIsotopologue,
    ion_charge,
    predict_diagnostic_isotopologues,
)
from mascope_tools.composition.envelope_tolerance import (
    DEFAULT_TOLERANCE,
    EnvelopeTolerance,
)
from mascope_tools.composition.line_model import line_detectable
from mascope_tools.composition.utils import parse_formula_tokens


def _mass(symbol: str, number: int) -> float:
    return float(nist_mass[symbol][number][0])


def _abundance(symbol: str, number: int) -> float:
    return float(nist_mass[symbol][number][1])


def _per_atom(symbol: str, heavy: int, light: int) -> float:
    """A heavy isotope's line per atom, over the all-light line."""
    return _abundance(symbol, heavy) / _abundance(symbol, light)


def ion_counts(ion_formula: str | None) -> dict[str, int]:
    """An ion's natural atoms by element, its charge left off. A labelled atom
    (``^N``) is not its element's."""
    if not ion_formula:
        return {}
    return parse_formula_tokens(str(ion_formula).strip().rstrip("+-").strip())


#: The instrument classes, as a batch partition names them.
CLASS_ORBITRAP = "orbi"
CLASS_TOF = "tof"

#: The verdicts every check shares.
UNTESTABLE = "untestable"


def _rounded(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _finite(values: Sequence[float]) -> list[float]:
    return [float(v) for v in values if v is not None and math.isfinite(v)]


# --- rule C: the 13C carbon count -------------------------------------------------

#: The 13C spacing, and the 13C line per carbon over the all-12C line.
D13C = _mass("C", 13) - _mass("C", 12)
R13C = _per_atom("C", 13, 12)

#: The 17O line per oxygen, which the +1 line also holds.
R17O = _per_atom("O", 17, 16)

#: The other light lines in an ion's +1 line, per atom.
M1_OTHER = {
    "H": _per_atom("H", 2, 1),
    "N": _per_atom("N", 15, 14),
    "O": R17O,
    "S": _per_atom("S", 33, 32),
    "Si": _per_atom("Si", 29, 28),
}

#: A spectrum counts where its 13C line is predicted at this S/N at least.
C_MIN_SNR13 = 10.0

#: The spectra a count needs.
C_NMIN = 8

#: The veto bar: a count misses where it lies further than max(abs, rel nC,
#: se se) from the ion's carbons.
C_TOL_ABS, C_TOL_REL, C_TOL_SE = 1.5, 0.25, 3.0

#: The fact's bar, max(abs, rel nC), asked of both readings.
C_FACT_ABS, C_FACT_REL = 1.0, 0.10

#: A "too many" reading whose +1 slot is another reading's line in more than
#: this share of the spectra is untestable.
C_OCC_MAX = 0.2

#: 13C must make at least this share of the +1 line for it to count carbons.
C_MIN_13C_SHARE = 0.5

#: The elements a reading must lack to set the batch's bias.
C_HETERO = ("F", "S", "Si", "Cl", "P", "I", "Br")

#: Rule C's verdicts.
C_AGREE = "agree"
C_AMBIGUOUS = "ambiguous"
C_CONTRADICT = "contradict"
C_SCAN_EDGE = "scan_edge"
C_EXEMPT_14N = "exempt_14N"

#: Why a carbon count is untestable.
REASON_FEW_SPECTRA = "few_spectra"
REASON_OTHER_LINES = "other_lines"
REASON_OCCUPIED = "occupied"
REASON_NO_AREA = "no_area"


def c13_share(counts: dict[str, int]) -> float:
    """13C's share of an ion's +1 line; 0 for an ion with no +1 line."""
    c13 = counts.get("C", 0) * R13C
    total = c13 + sum(counts.get(el, 0) * a for el, a in M1_OTHER.items())
    return c13 / total if total > 0 else 0.0


@dataclass(frozen=True)
class CarbonSpectrum:
    """One spectrum's monoisotopic line and the peak at its 13C spacing.

    :ivar height: The monoisotopic line's height.
    :ivar line_height: The 13C line's, or None where no peak stands there
        (read as 0: a missing line counts no carbons).
    :ivar area: The monoisotopic line's area, where the peak list has one.
    :ivar line_area: The 13C line's area.
    :ivar snr: The monoisotopic line's signal-to-noise, or None.
    :ivar occupied: Whether the 13C slot is another reading's line here.
    """

    height: float
    line_height: float | None = None
    area: float | None = None
    line_area: float | None = None
    snr: float | None = None
    occupied: bool = False


def _ratio_count(
    x0: np.ndarray, x1: np.ndarray, width: float, other: float
) -> tuple[float, float]:
    """A pooled line ratio as a carbon count, and its delta-method se."""
    s0 = float(x0.sum())
    ratio = float(x1.sum()) / s0
    n = x0.size
    residual = x1 - ratio * x0
    se = (
        math.sqrt(n / max(n - 1, 1) * float((residual**2).sum())) / s0
        if n > 1
        else math.nan
    )
    return (ratio / width - other) / R13C, se / width / R13C


@dataclass(frozen=True)
class CarbonReading:
    """Rule C's raw reading of one batch peak, before the batch's bias.

    :ivar n_carbon: The ion's carbons.
    :ivar n_spectra: The spectra holding its monoisotopic line.
    :ivar n_used: Those whose 13C line is predicted at :data:`C_MIN_SNR13`.
    :ivar n_area: The used spectra with an area read.
    :ivar c_area_raw: The carbon count by area; None without an area.
    :ivar c_height_raw: By height; None on no spectrum used.
    :ivar se_area: The area count's standard error.
    :ivar se_height: The height count's.
    :ivar occupied: The share of the used spectra whose 13C slot is another
        reading's line; None on none.
    :ivar c13_share: 13C's share of the +1 line (:func:`c13_share`).
    :ivar hetero: The neutral's atoms of :data:`C_HETERO`: an adduct's halide
        is the reagent's, not the analyte's, and leaves it in the bias.
    """

    n_carbon: int
    n_spectra: int
    n_used: int
    n_area: int
    c_area_raw: float | None
    c_height_raw: float | None
    se_area: float | None
    se_height: float | None
    occupied: float | None
    c13_share: float
    hetero: int

    @property
    def testable(self) -> bool:
        return self.n_used >= C_NMIN and self.c_area_raw is not None


def read_carbon_count(
    spectra: Sequence[CarbonSpectrum],
    ion_formula: str,
    mz: float,
    neutral_formula: str | None = None,
    *,
    unknown_snr: bool = False,
) -> CarbonReading | None:
    """Rule C's reading of a batch peak over its spectra.

    :param spectra: One per sample holding the monoisotopic line.
    :param ion_formula: The ion, with its charge.
    :param mz: The monoisotopic line's m/z, which sets the area's width factor.
    :param neutral_formula: The neutral it reads, whose heteroatoms decide
        whether it sets the batch's bias (the reference counts them on the
        neutral); the ion's where None.
    :param unknown_snr: Whether a spectrum with no S/N is used: the S/N
        condition is then read only where a spectrum gives one, as the
        reference's per-file count reads it.
    :return: The reading; None for an ion with no carbon.
    """
    counts = ion_counts(ion_formula)
    n_carbon = int(counts.get("C", 0))
    if n_carbon < 1:
        return None
    used = [
        s
        for s in spectra
        if s.height > 0
        and (
            s.snr * n_carbon * R13C >= C_MIN_SNR13
            if s.snr is not None and math.isfinite(s.snr)
            else unknown_snr
        )
    ]
    other = counts.get("O", 0) * R17O
    c_height = se_height = c_area = se_area = None
    if used:
        c_height, se_height = _ratio_count(
            np.array([s.height for s in used]),
            np.array([s.line_height or 0.0 for s in used]),
            1.0,
            other,
        )
    with_area = [s for s in used if s.area is not None and s.area > 0]
    if with_area and mz > 0:
        c_area, se_area = _ratio_count(
            np.array([s.area for s in with_area]),
            np.array([s.line_area or 0.0 for s in with_area]),
            ((mz + 1.0) / mz) ** 1.5,
            other,
        )
    return CarbonReading(
        n_carbon=n_carbon,
        n_spectra=len(spectra),
        n_used=len(used),
        n_area=len(with_area),
        c_area_raw=c_area,
        c_height_raw=c_height,
        se_area=se_area,
        se_height=se_height,
        occupied=(sum(s.occupied for s in used) / len(used)) if used else None,
        c13_share=c13_share(counts),
        hetero=sum(
            (ion_counts(neutral_formula) if neutral_formula else counts).get(el, 0)
            for el in C_HETERO
        ),
    )


def carbon_bias(readings: Sequence[CarbonReading]) -> tuple[float, float]:
    """The batch's relative misread of a carbon count, by area and by height:
    the median of (count - nC) / nC over every testable reading of a neutral
    that carries none of :data:`C_HETERO`; 0 where none is. The caller leaves
    out the readings at the scan's edge, as the reference does."""
    population = [r for r in readings if r.hetero == 0 and r.testable]
    biases = []
    for raw in ("c_area_raw", "c_height_raw"):
        misreads = _finite(
            [
                (getattr(r, raw) - r.n_carbon) / r.n_carbon
                for r in population
                if getattr(r, raw) is not None
            ]
        )
        biases.append(statistics.median(misreads) if misreads else 0.0)
    return biases[0], biases[1]


def veto_bar(n_carbon: int, se: float | None) -> float:
    """Rule C's veto bar: max(1.5, 0.25 nC, 3 se)."""
    se_part = C_TOL_SE * se if se is not None and math.isfinite(se) else 0.0
    return max(C_TOL_ABS, C_TOL_REL * n_carbon, se_part)


def fact_bar(n_carbon: int) -> float:
    """The fact's bar: max(1, 0.10 nC)."""
    return max(C_FACT_ABS, C_FACT_REL * n_carbon)


def carbon_range(c_area: float | None, c_height: float | None) -> list[int]:
    """Every carbon count n' both readings place within :func:`fact_bar` of
    n': the counts a formula of n' carbons would have passed with."""
    if c_area is None or c_height is None:
        return []
    if not (math.isfinite(c_area) and math.isfinite(c_height)):
        return []
    top = int(math.ceil(max(c_area, c_height) * 1.25)) + 2
    return [
        n
        for n in range(1, max(top, 1) + 1)
        if abs(c_area - n) <= fact_bar(n) and abs(c_height - n) <= fact_bar(n)
    ]


def range_text(counts: Sequence[int]) -> str:
    """A carbon range as the reference prints one: ``11-16``, ``13``,
    ``8-10,12``; empty for none."""
    runs: list[list[int]] = []
    for n in sorted(counts):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    return ",".join(
        str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}" for run in runs
    )


@dataclass(frozen=True)
class CarbonCount:
    """Rule C's reading of a batch peak, judged.

    :ivar reading: The raw reading.
    :ivar bias_area: The batch's bias it was divided by, by area.
    :ivar bias_height: By height.
    :ivar verdict: :data:`C_AGREE`, :data:`C_AMBIGUOUS`,
        :data:`C_CONTRADICT`, :data:`UNTESTABLE`, :data:`C_SCAN_EDGE` or
        :data:`C_EXEMPT_14N`.
    :ivar reason: Why it is untestable; else None.
    """

    reading: CarbonReading
    bias_area: float
    bias_height: float
    verdict: str
    reason: str | None = None

    @property
    def c_area(self) -> float | None:
        raw = self.reading.c_area_raw
        return None if raw is None else raw / (1.0 + self.bias_area)

    @property
    def c_height(self) -> float | None:
        raw = self.reading.c_height_raw
        return None if raw is None else raw / (1.0 + self.bias_height)

    @property
    def veto(self) -> bool:
        """Whether rule C refutes the formula."""
        return self.verdict == C_CONTRADICT

    @property
    def fact(self) -> bool:
        """Whether the reading is section 8's 13C fact: it agrees, and both
        readings lie within :func:`fact_bar` of the ion's carbons."""
        if self.verdict != C_AGREE or self.c_area is None or self.c_height is None:
            return False
        bar = fact_bar(self.reading.n_carbon)
        n = self.reading.n_carbon
        return abs(self.c_area - n) <= bar and abs(self.c_height - n) <= bar

    def to_json(self) -> dict:
        r = self.reading
        counts = carbon_range(self.c_area, self.c_height)
        return {
            "n_carbon": r.n_carbon,
            "n_spectra": r.n_spectra,
            "n_used": r.n_used,
            "n_area": r.n_area,
            "c_area": _rounded(self.c_area, 3),
            "c_height": _rounded(self.c_height, 3),
            "se_area": _rounded(r.se_area, 3),
            "se_height": _rounded(r.se_height, 3),
            "bias_area": _rounded(self.bias_area),
            "bias_height": _rounded(self.bias_height),
            "occupied": _rounded(r.occupied),
            "c13_share": _rounded(r.c13_share),
            "veto_bar_area": round(veto_bar(r.n_carbon, r.se_area), 3),
            "veto_bar_height": round(veto_bar(r.n_carbon, r.se_height), 3),
            "fact_bar": round(fact_bar(r.n_carbon), 3),
            "carbon_range": range_text(counts),
            "verdict": self.verdict,
            "reason": self.reason,
            "veto": self.veto,
            "fact": self.fact,
        }


def judge_carbon_count(
    reading: CarbonReading,
    bias: tuple[float, float] = (0.0, 0.0),
    *,
    scan_edge: bool = False,
    exempt: bool = False,
) -> CarbonCount:
    """Rule C's verdict on a reading.

    :param reading: :func:`read_carbon_count`.
    :param bias: :func:`carbon_bias` of the batch, by area and by height.
    :param scan_edge: Whether the ion sits under the partition's lowest m/z
        plus 1 Da, where its scan may have cut the 13C line.
    :param exempt: Whether the ion is a 14N nitrate cluster on a batch that
        also clusters on the labelled nitrate: its +1 slot sits 6.3 mDa above
        the taller 15N sibling's line.
    """

    def count(verdict: str, reason: str | None = None) -> CarbonCount:
        return CarbonCount(reading, bias[0], bias[1], verdict, reason)

    if scan_edge:
        return count(C_SCAN_EDGE)
    if exempt:
        return count(C_EXEMPT_14N)
    if reading.c13_share < C_MIN_13C_SHARE:
        return count(UNTESTABLE, REASON_OTHER_LINES)
    if reading.n_used < C_NMIN:
        return count(UNTESTABLE, REASON_FEW_SPECTRA)
    if reading.c_area_raw is None:
        return count(UNTESTABLE, REASON_NO_AREA)
    judged = count(C_AGREE)
    n = reading.n_carbon
    area_off = abs(judged.c_area - n) > veto_bar(n, reading.se_area)
    height_off = abs(judged.c_height - n) > veto_bar(n, reading.se_height)
    if not area_off:
        return judged
    if not height_off:
        return count(C_AMBIGUOUS)
    if judged.c_area > n and (reading.occupied or 0.0) > C_OCC_MAX:
        return count(UNTESTABLE, REASON_OCCUPIED)
    return count(C_CONTRADICT)


# --- REQ: a required line absent ------------------------------------------------

#: The element-signature lines REQ asks for, and the element each shows.
SIGNATURE_ISOTOPES = ("81Br", "37Cl", "34S", "29Si", "30Si")
SIGNATURE_ELEMENT = {"81Br": "Br", "37Cl": "Cl", "34S": "S", "29Si": "Si", "30Si": "Si"}
HALOGENS = ("Br", "Cl")

#: The detectable spectra a line is judged over, and the share of them it may
#: be present in and still be absent.
REQ_NMIN = 3
REQ_ABSENT_FRAC = 0.2

#: On a TOF-class partition: the spectra, the share seen under which the line
#: is absent, and the share of its height a line must reach to be seen.
REQ_TOF_NMIN = 10
REQ_TOF_SEEN_MAX = 0.3
REQ_TOF_SEEN_X = 0.6

#: On a TOF-class partition, an unseen line is blended where another line
#: within this many FWHM of it stands at least as tall as its prediction, or
#: the lines within :data:`REQ_SPLIT_FWHM` of it sum to
#: :data:`REQ_TOF_SEEN_X` of that.
REQ_BLEND_FWHM = 1.0
REQ_SPLIT_FWHM = 0.5

#: How tall the batch shows an element's lines: read off the readings whose
#: line is present in at least :data:`REQ_EFF_SEEN` of at least
#: :data:`REQ_NMIN` detectable spectra, from :data:`REQ_EFF_PAIRS` of them,
#: between :data:`REQ_EFF_FLOOR` and 1.
REQ_EFF_SEEN = 0.5
REQ_EFF_PAIRS = 3
REQ_EFF_FLOOR = 0.25

#: REQ's verdicts.
REQ_ABSENT = "absent"
REQ_PRESENT = "present"


def required_lines(
    ion_formula: str, resolution: float | None = None, klass: str | None = None
) -> tuple[DiagnosticIsotopologue, ...]:
    """The element-signature lines an ion must show: its 81Br and 37Cl lines
    (one atom's is 0.32 of its parent at the least, so the reference's bar of
    0.25 asks every one), and, on an ion with no halogen
    in an Orbitrap-class partition, its 34S, 29Si and 30Si lines where each
    carries half of its peak (``resolved``)."""
    counts = ion_counts(ion_formula)
    halogen = any(counts.get(el, 0) for el in HALOGENS)
    lines = []
    for line in predict_diagnostic_isotopologues(
        ion_formula, resolution, SIGNATURE_ISOTOPES
    ):
        element = SIGNATURE_ELEMENT[line.label]
        if element in HALOGENS:
            lines.append(line)
        elif not halogen and klass != CLASS_TOF and line.resolved:
            lines.append(line)
    return tuple(lines)


@dataclass(frozen=True)
class LineSpectrum:
    """One spectrum of a parent, for one of its predicted lines.

    :ivar parent: The parent's height.
    :ivar parent_snr: Its signal-to-noise, or None.
    :ivar line: The line's height there, or None where no peak stands there.
    :ivar tolerance: The envelope tolerance the spectrum's run fitted.
    :ivar fwhm: The peak width at the line, in Da; None where unknown, which
        reads no blend.
    :ivar nearby: Each other peak near the line there, but the parent: its
        distance from the line's predicted m/z, in Da, and its height.
    """

    parent: float
    parent_snr: float | None = None
    line: float | None = None
    tolerance: EnvelopeTolerance = DEFAULT_TOLERANCE
    fwhm: float | None = None
    nearby: tuple[tuple[float, float], ...] = ()


def _detectable(s: LineSpectrum, ratio: float) -> bool:
    return (
        s.parent > 0
        and s.parent_snr is not None
        and bool(line_detectable(ratio, s.parent_snr, tolerance=s.tolerance))
    )


def _seen(s: LineSpectrum, ratio: float, klass: str | None) -> bool:
    if s.line is None or not s.line > 0:
        return False
    if klass == CLASS_TOF:
        return s.line >= REQ_TOF_SEEN_X * ratio * s.parent
    return True


def _blended(s: LineSpectrum, ratio: float) -> bool:
    """Whether an unseen line may stand inside a taller neighbour: the
    reference's two blend guards."""
    if s.fwhm is None or not s.fwhm > 0:
        return False
    predicted = ratio * s.parent
    wide = max(
        (h for d, h in s.nearby if abs(d) <= REQ_BLEND_FWHM * s.fwhm), default=0.0
    )
    split = sum(h for d, h in s.nearby if abs(d) <= REQ_SPLIT_FWHM * s.fwhm)
    return wide >= predicted or split >= REQ_TOF_SEEN_X * predicted


def line_efficiency(
    cases: Sequence[tuple[str, float, Sequence[LineSpectrum]]],
) -> dict[str, tuple[float, int]]:
    """Element -> how tall the batch shows its lines against their
    prediction, and over how many readings (:data:`REQ_EFF_SEEN` and the
    constants beside it). An element with too few readings is left out,
    read at 1.

    :param cases: One ``(element, ratio, spectra)`` per required line.
    """
    per: dict[str, list[float]] = {}
    for element, ratio, spectra in cases:
        detectable = [s for s in spectra if _detectable(s, ratio)]
        if len(detectable) < REQ_NMIN:
            continue
        seen = [s for s in detectable if s.line is not None and s.line > 0]
        if len(seen) < REQ_EFF_SEEN * len(detectable):
            continue
        per.setdefault(element, []).append(
            statistics.median(s.line / (s.parent * ratio) for s in seen)
        )
    return {
        element: (
            min(max(statistics.median(values), REQ_EFF_FLOOR), 1.0),
            len(values),
        )
        for element, values in per.items()
        if len(values) >= REQ_EFF_PAIRS
    }


@dataclass(frozen=True)
class RequiredLine:
    """One required line read over the batch.

    :ivar label: The line (``81Br``).
    :ivar ratio: Its predicted share of the parent.
    :ivar efficiency: How tall the batch shows its element's lines.
    :ivar detectable: The spectra it is detectable in.
    :ivar present: Those it is present in.
    :ivar verdict: :data:`REQ_ABSENT`, :data:`REQ_PRESENT` or
        :data:`UNTESTABLE`.
    :ivar blended: The detectable spectra that test nothing, the line unseen
        beside a taller neighbour (a TOF-class partition's alone).
    """

    label: str
    ratio: float
    efficiency: float
    detectable: int
    present: int
    verdict: str
    blended: int = 0

    @property
    def share(self) -> float | None:
        """The share of the spectra that test the line it is present in."""
        tested = self.detectable - self.blended
        return self.present / tested if tested > 0 else None

    def to_json(self) -> dict:
        return {
            "label": self.label,
            "ratio": round(self.ratio, 6),
            "efficiency": round(self.efficiency, 4),
            "detectable": self.detectable,
            "present": self.present,
            "blended": self.blended,
            "share": _rounded(self.share),
            "verdict": self.verdict,
        }


def read_required_line(
    line: DiagnosticIsotopologue,
    spectra: Sequence[LineSpectrum],
    efficiency: float = 1.0,
    klass: str | None = None,
) -> RequiredLine:
    """Whether a required line is absent along the batch's spectra."""
    ratio = line.ratio * efficiency
    detectable = [s for s in spectra if _detectable(s, ratio)]
    seen = [_seen(s, line.ratio, klass) for s in detectable]
    present = sum(seen)
    tof = klass == CLASS_TOF
    blended = (
        sum(
            1
            for s, is_seen in zip(detectable, seen)
            if not is_seen and _blended(s, line.ratio)
        )
        if tof
        else 0
    )
    tested = len(detectable) - blended
    if tof:
        testable = tested >= REQ_TOF_NMIN and tested >= blended
        absent = present < REQ_TOF_SEEN_MAX * tested
    else:
        testable = tested >= REQ_NMIN
        absent = present <= REQ_ABSENT_FRAC * tested
    verdict = UNTESTABLE if not testable else REQ_ABSENT if absent else REQ_PRESENT
    return RequiredLine(
        line.label, line.ratio, efficiency, len(detectable), present, verdict, blended
    )


def required_verdict(lines: Sequence[RequiredLine]) -> str:
    """A reading's REQ verdict over its lines: absent where any is, present
    where any was testable, untestable otherwise."""
    verdicts = {line.verdict for line in lines}
    if REQ_ABSENT in verdicts:
        return REQ_ABSENT
    if REQ_PRESENT in verdicts:
        return REQ_PRESENT
    return UNTESTABLE


# --- HIGH: a line too high --------------------------------------------------------

#: The heavy spacings HIGH reads, and the element each needs in the ion
#: (18O and 13C2: any formula makes them).
HIGH_OFFSETS = {
    "81Br": _mass("Br", 81) - _mass("Br", 79),
    "37Cl": _mass("Cl", 37) - _mass("Cl", 35),
    "34S": _mass("S", 34) - _mass("S", 32),
    "30Si": _mass("Si", 30) - _mass("Si", 28),
    "18O": _mass("O", 18) - _mass("O", 16),
    "13C2": 2 * D13C,
}
HIGH_ELEMENT = {"81Br": "Br", "37Cl": "Cl", "34S": "S", "30Si": "Si"}

#: The heavy line per atom of each element.
HIGH_PER_ATOM = {
    "Br": _per_atom("Br", 81, 79),
    "Cl": _per_atom("Cl", 37, 35),
    "S": _per_atom("S", 34, 32),
    "Si": _per_atom("Si", 30, 28),
    "O": _per_atom("O", 18, 16),
}

#: How near the spacing a line is looked for, in ppm of the parent's m/z.
HIGH_TOL_PPM = {CLASS_ORBITRAP: 1.0, CLASS_TOF: 10.0}

#: The spectra, the share holding the line, the co-variation, the multiple of
#: the expected M+2 and the floor a line too high reaches.
HIGH_NMIN = 8
HIGH_FRAC, HIGH_RMIN, HIGH_XEXP, HIGH_FLOOR = 0.6, 0.8, 3.0, 0.2

#: Another reading's line in more than this share of its spectra holds the
#: slot; a line above expected + :data:`HIGH_CAP` is no isotope envelope.
HIGH_SLOT_MAX = 0.2
HIGH_CAP = 3.0

#: The non-isotopic +2 spacings an Orbitrap tells from a heavy one.
HIGH_ALIASES = {"F<->OH": 1.995660, "C3<->F2": 1.996810, "N2<->CH2O": 2.004410}

#: How near the parent's mass an ion carrying the element must fit.
HIGH_FIT_PPM = {CLASS_ORBITRAP: 5.0, CLASS_TOF: 20.0}

#: HIGH's verdicts.
HIGH_TOO_HIGH = "too_high"
HIGH_GUARDED = "guarded"
HIGH_CONSISTENT = "consistent"

_ELECTRON = 0.000548579909


def expected_m2(counts: dict[str, int]) -> float:
    """An ion's expected M+2 over its M0, first order per element, with the
    13C2 and 13C15N pairs."""
    nc, nn = counts.get("C", 0), counts.get("N", 0)
    a13, a15 = R13C, _per_atom("N", 15, 14)
    return (
        sum(counts.get(el, 0) * HIGH_PER_ATOM[el] for el in HIGH_PER_ATOM)
        + nc * (nc - 1) / 2 * a13**2
        + nc * nn * a13 * a15
    )


def element_fits(mz: float, element: str, k: int, ppm: float, sign: float) -> bool:
    """Whether a singly charged ion at ``mz`` can carry ``k`` atoms of
    ``element``: some CcHhNnOoSs rest (n <= 4, s <= 3, 0 <= h <= 2c + n + 4)
    makes up the rest of its mass within ``ppm``."""
    if not math.isfinite(mz) or mz <= 0:
        return True
    m = {
        "C": _mass("C", 12),
        "H": _mass("H", 1),
        "N": _mass("N", 14),
        "O": _mass("O", 16),
        "S": _mass("S", 32),
    }
    light = {"Br": _mass("Br", 79), "Cl": _mass("Cl", 35), "Si": _mass("Si", 28)}
    rest = mz + sign * _ELECTRON - k * light.get(element, m.get(element, 0.0))
    tol = mz * ppm * 1e-6
    if rest < -tol:
        return False
    if abs(rest) <= tol:
        return True
    c = np.arange(0, int(rest // m["C"]) + 1)
    n = np.arange(0, 5)
    o = np.arange(0, int(rest // m["O"]) + 1)
    s = np.arange(0, 4)
    cc, nn, oo, ss = np.meshgrid(c, n, o, s, indexing="ij")
    heavy = cc * m["C"] + nn * m["N"] + oo * m["O"] + ss * m["S"]
    h = np.round((rest - heavy) / m["H"])
    ok = (h >= 0) & (h <= 2 * cc + nn + 4) & (np.abs(heavy + h * m["H"] - rest) <= tol)
    return bool(ok.any())


@dataclass(frozen=True)
class HighSpectrum:
    """One spectrum of a parent at one heavy spacing.

    :ivar parent: The parent's height.
    :ivar parent_mz: Its m/z.
    :ivar parent_area: Its area, where read.
    :ivar line: The height of the peak at the spacing, or None.
    :ivar line_mz: Its m/z.
    :ivar line_area: Its area.
    :ivar occupied: Whether that peak is another reading's line here.
    """

    parent: float
    parent_mz: float
    parent_area: float | None = None
    line: float | None = None
    line_mz: float | None = None
    line_area: float | None = None
    occupied: bool = False


def _pearson(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) < 2:
        return None
    a, b = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    va, vb = float(((a - a.mean()) ** 2).sum()), float(((b - b.mean()) ** 2).sum())
    if not (va > 0 and vb > 0):
        return None
    return float(((a - a.mean()) * (b - b.mean())).sum() / math.sqrt(va * vb))


@dataclass(frozen=True)
class HighLine:
    """The line at one heavy spacing, read over the batch.

    :ivar label: The spacing (``81Br``).
    :ivar n_parent: The spectra holding the parent.
    :ivar n: Those holding the line too.
    :ivar ratio_area: The pooled line over parent, by area (by height where
        no area was read); None on none.
    :ivar ratio_height: By height.
    :ivar r: The co-variation of their logs; None under :data:`HIGH_NMIN`.
    :ivar offset_mda: The line's median offset from the spacing, in mDa.
    :ivar occupied: The share of the line's spectra another reading holds.
    :ivar high: Whether it reaches every bar of a line too high.
    :ivar guards: The guards that keep it from being one.
    """

    label: str
    n_parent: int
    n: int
    ratio_area: float | None
    ratio_height: float | None
    r: float | None
    offset_mda: float | None
    occupied: float
    high: bool
    guards: tuple[str, ...] = ()

    def to_json(self) -> dict:
        return {
            "label": self.label,
            "n_parent": self.n_parent,
            "n": self.n,
            "presence": _rounded(self.n / self.n_parent if self.n_parent else None),
            "ratio_area": _rounded(self.ratio_area),
            "ratio_height": _rounded(self.ratio_height),
            "r": _rounded(self.r),
            "offset_mda": _rounded(self.offset_mda, 3),
            "occupied": _rounded(self.occupied),
            "guards": list(self.guards),
        }


#: Why a line that reaches the bars is not a line too high.
GUARD_SLOT = "slot"
GUARD_ALIAS = "alias"
GUARD_CAP = "cap"
GUARD_FIT = "fit"


def read_high_line(
    label: str,
    spectra: Sequence[HighSpectrum],
    expected: float,
    counts: dict[str, int],
    *,
    klass: str | None = None,
    sign: float = 1.0,
) -> HighLine:
    """The line at one heavy spacing over a parent's spectra, and whether it
    is a line too high for the ion (:data:`HIGH_XEXP` and the bars beside
    it), with the guards that keep it from being one."""
    both = [s for s in spectra if s.line is not None and s.line > 0 and s.parent > 0]
    n_parent = len(spectra)
    ratio_height = (
        sum(s.line for s in both) / sum(s.parent for s in both) if both else None
    )
    # Areas where every spectrum holding both has them; heights otherwise.
    by_area = bool(both) and all(s.parent_area and s.line_area for s in both)
    ratio_area = (
        sum(s.line_area for s in both) / sum(s.parent_area for s in both)
        if by_area
        else ratio_height
    )
    x = [math.log(s.parent_area if by_area else s.parent) for s in both]
    y = [math.log(s.line_area if by_area else s.line) for s in both]
    r = _pearson(x, y) if len(both) >= HIGH_NMIN else None
    offsets = _finite(
        [
            (s.line_mz - s.parent_mz - HIGH_OFFSETS[label]) * 1e3
            for s in both
            if s.line_mz
        ]
    )
    offset = statistics.median(offsets) if offsets else None
    occupied = sum(s.occupied for s in both) / len(both) if both else 0.0
    reaches = (
        n_parent >= HIGH_NMIN
        and len(both) >= HIGH_FRAC * n_parent
        and r is not None
        and r >= HIGH_RMIN
        and ratio_area is not None
        and ratio_height is not None
        and min(ratio_area, ratio_height) >= max(HIGH_FLOOR, HIGH_XEXP * expected)
    )
    guards: list[str] = []
    if reaches:
        if occupied > HIGH_SLOT_MAX:
            guards.append(GUARD_SLOT)
        if klass == CLASS_ORBITRAP and offset is not None:
            position = HIGH_OFFSETS[label] + offset / 1e3
            nearest = min(abs(position - a) for a in HIGH_ALIASES.values())
            if nearest < abs(offset) / 1e3:
                guards.append(GUARD_ALIAS)
        if max(ratio_area, ratio_height) > expected + HIGH_CAP:
            guards.append(GUARD_CAP)
        element = HIGH_ELEMENT.get(label)
        if element and not counts.get(element, 0):
            k = max(1, round(min(ratio_area, ratio_height) / HIGH_PER_ATOM[element]))
            mz = statistics.median(s.parent_mz for s in spectra)
            if not element_fits(mz, element, k, HIGH_FIT_PPM.get(klass, 5.0), sign):
                guards.append(GUARD_FIT)
    return HighLine(
        label,
        n_parent,
        len(both),
        ratio_area,
        ratio_height,
        r,
        offset,
        occupied,
        reaches and not guards,
        tuple(guards),
    )


def high_verdict(lines: Sequence[HighLine]) -> tuple[str, HighLine | None]:
    """A reading's HIGH verdict and the line it names: too high where a line
    is, guarded where one reached the bars but a guard held, consistent
    otherwise (naming the tallest line against the expected M+2)."""
    for verdict, pick in (
        (HIGH_TOO_HIGH, [line for line in lines if line.high]),
        (HIGH_GUARDED, [line for line in lines if line.guards]),
    ):
        if pick:
            return verdict, max(pick, key=lambda line: line.ratio_area or 0.0)
    read = [line for line in lines if line.ratio_area is not None]
    if not read:
        return HIGH_CONSISTENT, lines[0] if lines else None
    return HIGH_CONSISTENT, max(read, key=lambda line: line.ratio_area)


# --- the label's refutations ------------------------------------------------------

#: The 15N - 14N spacing a labelled cluster sits above its 14N line.
DELTA_15N = _mass("N", 15) - _mass("N", 14)

#: A 14N line above this multiple of the batch's cluster ratio is in excess:
#: the impurity and ambient 14N do not explain it.
LABEL_RATIO_HI = 2.0

#: The neutrals whose labelled clusters set the cluster ratio: CHO alone.
CLUSTER_ELEMENTS = frozenset({"C", "H", "O"})

#: The 15N partner is absent where it is in no more than this share of at
#: least :data:`PARTNER_MIN_SPECTRA` spectra of the 14N line.
PARTNER_ABSENT_SHARE = 0.2
PARTNER_MIN_SPECTRA = 10

#: An excess line whose partner is in at least this share of its spectra
#: still shows its neutral's cluster.
PARTNER_PRESENT_SHARE = 0.8

#: The 13C shadow: a 14N line CxHyNOz sits this far below the 13C line of
#: C(x+1)H(y+1)Oz (13C + 12C + H - 14N, 8.106 mDa) ...
SHADOW_DMZ = D13C + _mass("C", 12) + _mass("H", 1) - _mass("N", 14)
#: ... and is its shadow where, over at least SHADOW_N_MIN spectra holding
#: both, it runs at no more than SHADOW_S_MAX of it, follows it within
#: SHADOW_SD_MAX in log and at SHADOW_R_MIN, that line is the ion's 13C line
#: (its share over the ion's carbons in SHADOW_C13), and it follows that line
#: more tightly than its own 15N partner.
SHADOW_N_MIN = 50
SHADOW_S_MAX = 1.0 / 3.0
SHADOW_SD_MAX = 0.15
SHADOW_R_MIN = 0.9
SHADOW_C13 = (0.5, 1.6)

#: The 14N line's states.
LABEL_CONSISTENT = "consistent"
LABEL_EXCESS = "excess"
LABEL_ABSENT = "absent"
LABEL_SHADOW = "shadow"

#: A 15N reading without its 14N twin (the twin's ``absent`` verdict).
LABEL_NO_TWIN = "no_twin"

#: The states that refute a 14N line.
LABEL_REFUTED = (LABEL_EXCESS, LABEL_ABSENT, LABEL_SHADOW)


def _sd(values: Sequence[float]) -> float | None:
    return statistics.stdev(values) if len(values) >= 2 else None


@dataclass(frozen=True)
class ShadowReading:
    """A 14N line against the 13C line of the committed ion 8.1 mDa above it.

    :ivar n: The spectra holding both.
    :ivar ratio: The median of the 14N line over the 13C line.
    :ivar sd: The standard deviation of their log ratio.
    :ivar r: The co-variation of their logs.
    :ivar c13: The 13C line over that ion's monoisotopic line, over its
        carbons' 13C share: 1 for its own 13C line.
    :ivar twin_sd: The log ratio's spread against the 14N line's own 15N
        partner, where read over :data:`PARTNER_MIN_SPECTRA` spectra.
    """

    n: int
    ratio: float | None
    sd: float | None
    r: float | None
    c13: float | None
    twin_sd: float | None

    @property
    def holds(self) -> bool:
        return (
            self.n >= SHADOW_N_MIN
            and self.ratio is not None
            and self.ratio <= SHADOW_S_MAX
            and self.sd is not None
            and self.sd <= SHADOW_SD_MAX
            and self.r is not None
            and self.r >= SHADOW_R_MIN
            and self.c13 is not None
            and SHADOW_C13[0] <= self.c13 <= SHADOW_C13[1]
            and (self.twin_sd is None or self.sd < self.twin_sd)
        )

    def to_json(self) -> dict:
        return {
            "n": self.n,
            "ratio": _rounded(self.ratio),
            "sd": _rounded(self.sd),
            "r": _rounded(self.r),
            "c13": _rounded(self.c13),
            "twin_sd": _rounded(self.twin_sd),
            "holds": self.holds,
        }


def read_shadow(
    spectra: Sequence[tuple[float, float | None, float | None, float | None]],
    n_carbon: int,
) -> ShadowReading:
    """The shadow test of a 14N line.

    :param spectra: One ``(h14, h13, h12, h15)`` per spectrum of the 14N
        line: its height, the 13C line's above it, that ion's monoisotopic
        line's, and the 14N line's 15N partner's; None where absent.
    :param n_carbon: The carbons of the ion whose 13C line it is.
    """
    both = [(h14, h13, h12) for h14, h13, h12, _ in spectra if h14 and h13]
    logs = [math.log(h14 / h13) for h14, h13, _ in both]
    c13 = [h13 / h12 for _, h13, h12 in both if h12]
    twins = [math.log(h14 / h15) for h14, _, _, h15 in spectra if h14 and h15]
    return ShadowReading(
        n=len(both),
        ratio=statistics.median(h14 / h13 for h14, h13, _ in both) if both else None,
        sd=_sd(logs),
        r=_pearson([math.log(b[0]) for b in both], [math.log(b[1]) for b in both]),
        c13=(
            statistics.median(c13) / (n_carbon * R13C) if c13 and n_carbon > 0 else None
        ),
        twin_sd=_sd(twins) if len(twins) >= PARTNER_MIN_SPECTRA else None,
    )


def cluster_neutral(formula: str | None) -> bool:
    """Whether a neutral may set the cluster ratio: it holds carbon and
    nothing but :data:`CLUSTER_ELEMENTS`."""
    counts = {el: n for el, n in ion_counts(formula).items() if n}
    return bool(counts.get("C")) and set(counts) <= CLUSTER_ELEMENTS


def reference_ratios(
    pairs: dict[str, tuple[float | None, float | None]], judged: int | None
) -> dict[str, float] | None:
    """A cluster reference's 14N/15N, per spectrum holding both lines; None
    where it is no reference: both lines in fewer than
    :data:`~diagnostic_isotopologues.MIN_JUDGED` spectra, or its impurity
    twin detectable in fewer (``judged``).

    :param pairs: Spectrum -> ``(h14, h15)``, None where a line is not there.
    :param judged: The spectra its twin read could tell the impurity in.
    """
    ratios = {
        spectrum: h14 / h15
        for spectrum, (h14, h15) in pairs.items()
        if h14 and h15 and h14 > 0 and h15 > 0
    }
    if len(ratios) < MIN_JUDGED or (judged or 0) < MIN_JUDGED:
        return None
    return ratios


def cluster_ratio(references: Sequence[dict[str, float]]) -> dict[str, float]:
    """Spectrum -> the batch's cluster ratio: the median 14N/15N over the
    references holding both lines there."""
    per: dict[str, list[float]] = {}
    for ratios in references:
        for spectrum, ratio in ratios.items():
            per.setdefault(spectrum, []).append(ratio)
    return {spectrum: statistics.median(values) for spectrum, values in per.items()}


@dataclass(frozen=True)
class LabelLine:
    """A 14N line read against its 15N partner.

    :ivar n14: The spectra holding the 14N line.
    :ivar n_both: Those holding its partner too.
    :ivar n_ratio: Those of them with a cluster ratio.
    :ivar excess: The median of the line over its partner, over the batch's
        cluster ratio; None where no spectrum holds both with one.
    :ivar cluster_ratio: The median cluster ratio over those spectra.
    :ivar state: :data:`LABEL_CONSISTENT`, :data:`LABEL_EXCESS`,
        :data:`LABEL_ABSENT`, :data:`LABEL_SHADOW` or :data:`UNTESTABLE`.
    :ivar shadow: The shadow test, where it ran.
    """

    n14: int
    n_both: int
    excess: float | None
    state: str
    shadow: ShadowReading | None = None
    n_ratio: int = 0
    cluster_ratio: float | None = None

    @property
    def partner_share(self) -> float | None:
        return self.n_both / self.n14 if self.n14 else None

    @property
    def refuted(self) -> bool:
        return self.state in LABEL_REFUTED

    @property
    def alien(self) -> bool:
        """Whether the label shows the line is another ion: absent, shadow or
        untestable, or in excess with its partner in fewer than
        :data:`PARTNER_PRESENT_SHARE` of its spectra."""
        if self.state in (LABEL_ABSENT, LABEL_SHADOW, UNTESTABLE):
            return True
        return (
            self.state == LABEL_EXCESS
            and (self.partner_share or 0.0) < PARTNER_PRESENT_SHARE
        )

    def to_json(self) -> dict:
        return {
            "n14": self.n14,
            "n_both": self.n_both,
            "n_ratio": self.n_ratio,
            "partner_share": _rounded(self.partner_share),
            "cluster_ratio": _rounded(self.cluster_ratio, 6),
            "excess": _rounded(self.excess),
            "shadow": None if self.shadow is None else self.shadow.to_json(),
            "state": self.state,
            "refuted": self.refuted,
            "alien": self.alien,
        }


def read_label_line(
    pairs: Sequence[tuple[float, float | None, float | None]],
    shadow: ShadowReading | None = None,
) -> LabelLine:
    """A 14N line's state against its 15N partner.

    :param pairs: One ``(h14, h15, k)`` per spectrum holding the 14N line:
        the partner's height, None where it is not there, and the batch's
        cluster ratio there (:func:`cluster_ratio`), None where none is read.
    :param shadow: The shadow test, on an Orbitrap where the ion 8.1 mDa
        above is committed.
    """
    lines = [(h14, h15, k) for h14, h15, k in pairs if h14 and h14 > 0]
    both = [(h14, h15, k) for h14, h15, k in lines if h15 and h15 > 0]
    rated = [(h14 / h15, k) for h14, h15, k in both if k and k > 0]
    excess = statistics.median(q / k for q, k in rated) if rated else None
    k_median = statistics.median(k for _, k in rated) if rated else None

    def line(state: str) -> LabelLine:
        return LabelLine(
            len(lines), len(both), excess, state, shadow, len(rated), k_median
        )

    if shadow is not None and shadow.holds:
        return line(LABEL_SHADOW)
    if len(lines) >= PARTNER_MIN_SPECTRA and len(both) <= PARTNER_ABSENT_SHARE * len(
        lines
    ):
        return line(LABEL_ABSENT)
    if len(rated) < MIN_JUDGED or excess is None:
        return line(UNTESTABLE)
    return line(LABEL_EXCESS if excess > LABEL_RATIO_HI else LABEL_CONSISTENT)


def shadow_ion(ion_formula: str | None) -> str | None:
    """The ion whose 13C line a 14N line CxHyNOz could shadow,
    C(x+1)H(y+1)Oz with the same charge; None for an ion with no single
    natural nitrogen or a labelled atom."""
    if not ion_formula or "^" in ion_formula:
        return None
    charge = ion_charge(ion_formula)
    counts = ion_counts(ion_formula)
    if not charge or counts.get("N") != 1:
        return None
    counts = {**counts, "N": 0}
    counts["C"] = counts.get("C", 0) + 1
    counts["H"] = counts.get("H", 0) + 1
    order = ["C", "H"] + sorted(el for el in counts if el not in ("C", "H"))
    body = "".join(
        f"{el}{counts[el] if counts[el] != 1 else ''}" for el in order if counts[el]
    )
    sign = "+" if charge > 0 else "-"
    return body + sign * abs(charge)


def thresholds() -> dict:
    """The constants a reading was made under, as a run records them."""
    return {
        "c_min_snr13": C_MIN_SNR13,
        "c_nmin": C_NMIN,
        "c_veto_bar": [C_TOL_ABS, C_TOL_REL, C_TOL_SE],
        "c_fact_bar": [C_FACT_ABS, C_FACT_REL],
        "c_occ_max": C_OCC_MAX,
        "c_min_13c_share": C_MIN_13C_SHARE,
        "req_nmin": REQ_NMIN,
        "req_absent_frac": REQ_ABSENT_FRAC,
        "req_tof": [REQ_TOF_NMIN, REQ_TOF_SEEN_MAX, REQ_TOF_SEEN_X],
        "req_tof_blend_fwhm": [REQ_BLEND_FWHM, REQ_SPLIT_FWHM],
        "high_nmin": HIGH_NMIN,
        "high_bars": [HIGH_FRAC, HIGH_RMIN, HIGH_XEXP, HIGH_FLOOR],
        "high_tol_ppm": HIGH_TOL_PPM,
        "label_ratio_hi": LABEL_RATIO_HI,
        "cluster_elements": sorted(CLUSTER_ELEMENTS),
        "cluster_min_judged": MIN_JUDGED,
        "partner": [PARTNER_ABSENT_SHARE, PARTNER_MIN_SPECTRA, PARTNER_PRESENT_SHARE],
        "shadow": [SHADOW_N_MIN, SHADOW_S_MAX, SHADOW_SD_MAX, SHADOW_R_MIN],
    }


__all__ = [
    "CLASS_ORBITRAP",
    "CLASS_TOF",
    "C_AGREE",
    "C_AMBIGUOUS",
    "C_CONTRADICT",
    "C_EXEMPT_14N",
    "C_NMIN",
    "C_SCAN_EDGE",
    "D13C",
    "DELTA_15N",
    "HIGH_CONSISTENT",
    "HIGH_GUARDED",
    "HIGH_OFFSETS",
    "HIGH_TOL_PPM",
    "HIGH_TOO_HIGH",
    "LABEL_ABSENT",
    "LABEL_CONSISTENT",
    "LABEL_EXCESS",
    "LABEL_NO_TWIN",
    "LABEL_SHADOW",
    "R13C",
    "REQ_ABSENT",
    "REQ_PRESENT",
    "SHADOW_DMZ",
    "SIGNATURE_ELEMENT",
    "SIGNATURE_ISOTOPES",
    "UNTESTABLE",
    "CarbonCount",
    "CarbonReading",
    "CarbonSpectrum",
    "HighLine",
    "HighSpectrum",
    "LabelLine",
    "LineSpectrum",
    "RequiredLine",
    "ShadowReading",
    "c13_share",
    "carbon_bias",
    "cluster_neutral",
    "cluster_ratio",
    "carbon_range",
    "element_fits",
    "expected_m2",
    "fact_bar",
    "high_verdict",
    "ion_counts",
    "judge_carbon_count",
    "line_efficiency",
    "range_text",
    "read_carbon_count",
    "read_high_line",
    "read_label_line",
    "read_required_line",
    "read_shadow",
    "reference_ratios",
    "required_lines",
    "required_verdict",
    "shadow_ion",
    "thresholds",
    "veto_bar",
]
