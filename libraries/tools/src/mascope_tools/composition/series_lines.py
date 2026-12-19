"""A batch peak's isotope lines read along the batch's series, and the 13C gate: facts.

The reference engine reads an Orbitrap batch's isotope lines as positive facts
along the batch's series, not by a vote over files (peaky ``v0.11.0b1``,
``docs/EVIDENCE_LEVELS.md`` section 5.3.1, "M10"; its
``assignment/levels/isoseries.py``). A source the series cannot read, a
source of one file, keeps the **13C gate** (section 8; ``lines.c13_gate``
there). This module is the pure half of both, written from the contract with
its constants. It reads what the caller found in each file (``line_tests``'s
:class:`~mascope_tools.composition.line_tests.Seen`) and decides nothing on a
tier or a level: the identification level reads the facts (MAS-1634). It is a
fact only: it never contradicts a reading, which ``line_tests``'s test (a)
does.

The series line test
--------------------

- **Files**: every file of the batch's series where the reading's own line
  is stamped, not only those whose run committed it. The caller names them.
- **Pool** (:class:`SeriesPool`): the files where the line's predicted S/N,
  the parent's S/N times the line's share, reaches :data:`SNR`. There is no
  least number of files. A file under it is never pooled: a line under an
  S/N of about seven is lost before peak picking, and pooling such files
  reads the line low.
- **Reading**: in each pooled file, the tallest peak no artifact holds in the
  line's window. The file is untestable where the line lies off its scan,
  only artifacts hold the window (*shadowed*), or another reading holds the
  peak (*occupied*); no peak there reads height 0. R is the pooled heights
  over the pooled parents' heights times the line's share; ``R_main`` the
  same against its main member's share alone.
- **Band** (:func:`calibrate`, :func:`judging_band`): per run and per (line,
  bin of the highest predicted S/N among the testable files, :data:`BINS`),
  the median of log R over the run's committed readings no batch veto
  refutes, plus or minus :data:`BAND_K` robust standard deviations
  (:data:`MAD_SIGMA` times the median absolute deviation, at least
  :data:`BAND_MIN_RSD`), from :data:`BAND_MIN_N` points. A line's bias
  follows its S/N (13C reads about 0.90 of its share at S/N 10 to 12 and
  0.94 above 15), so one band per run lets wrong carbon counts through. A
  bin short of points falls back to the line's band over every bin, then to
  ``line_tests.BAND`` of the efficiency-corrected prediction.
- **Fact** (:func:`judge`, :func:`series_matched`): R or ``R_main`` in band
  gives the line's elements. C comes from the line ``13C`` alone: a line
  only 13C makes (``13C2``) is listed only where ``13C`` passes, and a
  composite line gives its other elements, never C.
- **The carbon range** (:func:`carbon_range`): the counts nC' the observed
  13C reading admits. A formula of nC' carbons predicts the 13C line nC'/nC
  times the line of nC (one 13C atom's share of the all-12C line is linear in
  the count), so the same reading reads R x nC/nC' as nC'. nC' is admitted
  where that lies in the band that judged the line, or in the band nC''s own
  line would be judged by, at the S/N s_max x nC'/nC, where that is
  :data:`SNR` or more. The range is exactly {nC} where the count is
  resolved; otherwise the fact stays and reads :data:`C13_OPEN`.

The 13C gate
------------

On a source of one file, or one whose series gives no S/N, the 13C line gives
C where it is predicted at :data:`SNR` and its measured over predicted ratio
lies in the run's own 13C band (:func:`gate_band`): median plus or minus
:data:`GATE_K` robust standard deviations from :data:`BAND_MIN_N` points, and
from :data:`GATE_FULL_N` on the wider of the 0.5 to 99.5 % range
(:data:`GATE_Q`) and median plus or minus :data:`GATE_FULL_K` robust standard
deviations. A point is one committed reading's median log ratio over its files
at that S/N where the line is testable and there in half of them. A run short
of points judges against ``line_tests.BAND`` (:func:`gate_verdict`). A fact
needs the line in band in ``line_tests.MATCH_FRAC`` of at least ``nmin`` files.

Where Mascope reads differently, the caller says so.

References: the robust standard deviation as 1.4826 times the median absolute
deviation, Rousseeuw & Croux, J. Am. Stat. Assoc. 1993, 88, 1273; isotope
abundances, the IUPAC values as ``pyteomics`` carries them (Meija et al., Pure
Appl. Chem. 2016, 88, 293); the carbon count from the 13C line, McLafferty &
Turecek, Interpretation of Mass Spectra, 4th ed. 1993, ch. 2.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from mascope_tools.composition.line_tests import (
    ABSENT,
    BAND,
    FREE,
    FULL,
    MATCH_FRAC,
    FileLines,
    Line,
    LineRecord,
    Seen,
    judge_lines,
)
from mascope_tools.composition.line_tests import DET_SNR as SNR


# --- The constants (the contract's section 11) ---------------------------------

#: The predicted-S/N bins of a run's bands: [10, 15), [15, 30), [30, inf).
BINS = (SNR, 15.0, 30.0, math.inf)
#: The bins' names in a record.
BIN_NAMES = ("10-15", "15-30", "30+")

#: Points a band needs; the robust sd's floor (log R); its half-width in
#: robust sd.
BAND_MIN_N = 15
BAND_MIN_RSD = 0.02
BAND_K = 4.0
#: The median absolute deviation's scale to a normal standard deviation.
MAD_SIGMA = 1.4826

#: Which band judged a line: the run's own for its bin, its own over every
#: bin, or the fixed ``line_tests.BAND``.
SOURCE_BIN = "own_bin"
SOURCE_LABEL = "own_label"
SOURCE_FIXED = "fixed"

#: The line C rests on, and what a 13C fact reads where its count is not
#: resolved.
C13_LABEL = "13C"
C13_OPEN = "13C line in band (count not resolved)"

#: The counts the carbon range tries: 1 to this many times nC, plus
#: :data:`C_RANGE_PLUS`.
C_RANGE_TIMES = 4
C_RANGE_PLUS = 10

#: The 13C gate's band: half-width in robust sd under :data:`GATE_FULL_N`
#: points; from it, the wider of the quantiles :data:`GATE_Q` and
#: :data:`GATE_FULL_K` robust sd.
GATE_K = 5.0
GATE_FULL_N = 100
GATE_FULL_K = 4.0
GATE_Q = (0.005, 0.995)
#: Which band judged a 13C gate: the run's own, or the fixed one.
GATE_OWN = "own"
GATE_FIXED = "fixed"

#: Why a line, or a reading, has no series reading.
WHY_NO_FILE_AT_SNR = "no_file_at_snr"
WHY_UNTESTABLE = "untestable"
WHY_FEW_FILES = "few_files"
WHY_NO_LINE = "no_13c_line"


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _log(value: float | None) -> float:
    return math.log(value) if value is not None and value > 0 else -math.inf


def in_scope(line: Line) -> bool:
    """Whether the series test judges a line: a testable natural line, not
    the labelled reagent's 14N line, which keeps the vote."""
    return line.mode == FULL and line.testable


def snr_bin(snr: float | None) -> int | None:
    """The band bin of a predicted S/N (:data:`BINS`); None under the
    first."""
    if snr is None or not math.isfinite(snr):
        return None
    for index in range(len(BINS) - 1):
        if BINS[index] <= snr < BINS[index + 1]:
            return index
    return None


# --- The band -----------------------------------------------------------------------


@dataclass(frozen=True)
class Band:
    """A band of log R: its ends, the points it rests on, their median and
    robust sd."""

    lo: float
    hi: float
    n: int
    median: float
    rsd: float

    def holds(self, *ratios: float | None) -> bool:
        """Whether any of the positive ratios lies in it."""
        return any(self.lo <= _log(r) <= self.hi for r in ratios if r and r > 0)

    def to_json(self) -> dict:
        """The band as ratios (its ends and median), with its points and its
        robust sd in log units."""
        return {
            "lo": _round(math.exp(self.lo)),
            "hi": _round(math.exp(self.hi)),
            "median": _round(math.exp(self.median)),
            "rsd": _round(self.rsd),
            "points": self.n,
        }


def _robust(points: np.ndarray) -> tuple[float, float]:
    median = float(np.median(points))
    mad = float(np.median(np.abs(points - median)))
    return median, max(BAND_MIN_RSD, MAD_SIGMA * mad)


def band_of(points: Iterable[float]) -> Band:
    """The band of some log R points: median +- :data:`BAND_K` robust sd."""
    values = np.asarray(list(points), dtype=float)
    median, rsd = _robust(values)
    return Band(
        median - BAND_K * rsd, median + BAND_K * rsd, int(values.size), median, rsd
    )


@dataclass
class Bands:
    """A run's bands: per (line label, bin), per label over every bin, and
    each label's points per bin, a bin short of a band's included."""

    by_bin: dict[tuple[str, int], Band] = field(default_factory=dict)
    by_label: dict[str, Band] = field(default_factory=dict)
    points: dict[str, list[int]] = field(default_factory=dict)

    def to_json(self) -> dict:
        """Per label: each bin's points and band, its band over every bin,
        and the band a bin short of its own falls back to."""
        out = {}
        for label in sorted(self.points):
            bins = {}
            for index, name in enumerate(BIN_NAMES):
                band = self.by_bin.get((label, index))
                bins[name] = (
                    band.to_json()
                    if band is not None
                    else {"points": self.points[label][index]}
                )
            whole = self.by_label.get(label)
            out[label] = {
                "bins": bins,
                "all": whole.to_json() if whole is not None else None,
                "fallback": SOURCE_LABEL if whole is not None else SOURCE_FIXED,
            }
        return out


def calibrate(points: Iterable[tuple[str, float, float]]) -> Bands:
    """A run's bands (the module's docstring) from its calibration points.

    :param points: Per committed, unrefuted reading and line in scope, read
        testable at a positive R: the line's label, its s_max and its R.
    """
    by_label: dict[str, list[tuple[int, float]]] = {}
    for label, s_max, r in points:
        index = snr_bin(s_max)
        if index is None or not r > 0:
            continue
        by_label.setdefault(label, []).append((index, math.log(r)))
    bands = Bands()
    for label, held in by_label.items():
        bands.points[label] = [
            sum(1 for index, _ in held if index == b) for b in range(len(BIN_NAMES))
        ]
        if len(held) >= BAND_MIN_N:
            bands.by_label[label] = band_of(value for _, value in held)
        for b in range(len(BIN_NAMES)):
            values = [value for index, value in held if index == b]
            if len(values) >= BAND_MIN_N:
                bands.by_bin[(label, b)] = band_of(values)
    return bands


@dataclass(frozen=True)
class Judging:
    """The band that judges a line at an S/N, and where it came from."""

    band: Band
    source: str
    bin: int | None

    def to_json(self) -> dict:
        out = {
            "source": self.source,
            "lo": _round(math.exp(self.band.lo)),
            "hi": _round(math.exp(self.band.hi)),
        }
        if self.source != SOURCE_FIXED:
            out["points"] = self.band.n
        if self.source == SOURCE_BIN and self.bin is not None:
            out["bin"] = BIN_NAMES[self.bin]
        return out


def judging_band(
    bands: Bands, line: Line, snr: float, eff: Mapping[str, float]
) -> Judging:
    """The band judging ``line`` at a predicted S/N: its bin's, else its
    label's over every bin, else ``line_tests.BAND`` of the prediction
    corrected by the run's efficiency of its elements (the lowest)."""
    index = snr_bin(snr)
    if index is not None and (line.label, index) in bands.by_bin:
        return Judging(bands.by_bin[(line.label, index)], SOURCE_BIN, index)
    if line.label in bands.by_label:
        return Judging(bands.by_label[line.label], SOURCE_LABEL, None)
    factor = min((eff.get(element, 1.0) for element in line.elements), default=1.0)
    lo, hi = math.log(BAND[0] * factor), math.log(BAND[1] * factor)
    return Judging(Band(lo, hi, 0, 0.5 * (lo + hi), 0.0), SOURCE_FIXED, None)


# --- The series reading --------------------------------------------------------------


@dataclass(frozen=True)
class SeriesReading:
    """A line read along a reading's series.

    :ivar pooled: The files at predicted S/N :data:`SNR` and over.
    :ivar tested: Of those, the files the line was testable in.
    :ivar found: Of those, the files a peak stood in.
    :ivar r: The pooled reading, against the line's share.
    :ivar r_main: The same, against its main member's share alone.
    :ivar s_max: The highest predicted S/N among the testable files.
    :ivar why: Why it is untestable, where it is.
    """

    pooled: int
    tested: int = 0
    found: int = 0
    r: float | None = None
    r_main: float | None = None
    s_max: float | None = None
    why: str | None = None

    @property
    def testable(self) -> bool:
        return self.tested > 0 and self.r is not None


@dataclass
class SeriesPool:
    """One line's files, pooled as they are read (the module's docstring).

    :ivar line: The line.
    :ivar ratio_main: Its main member's share; None reads its whole share.
    """

    line: Line
    ratio_main: float | None = None
    pooled: int = 0
    tested: int = 0
    found: int = 0
    heights: float = 0.0
    parents: float = 0.0
    s_max: float | None = None

    def predicted_snr(self, height: float, snr: float | None) -> float | None:
        """The line's predicted S/N in a file, where the parent's S/N is
        known and its height positive."""
        if snr is None or not math.isfinite(snr) or not height > 0:
            return None
        return snr * self.line.ratio

    def pools(self, height: float, snr: float | None) -> bool:
        """Whether a file joins the pool (:data:`SNR`): the caller reads the
        line only there."""
        predicted = self.predicted_snr(height, snr)
        return predicted is not None and predicted >= SNR

    def add(self, height: float, snr: float | None, seen: Seen | None) -> None:
        """One file: the parent's height and S/N, and what the file holds
        at the line. A file under the pool's S/N, or that read nothing there,
        adds nothing but its count."""
        if not self.pools(height, snr):
            return
        self.pooled += 1
        if seen is None or seen.state not in (FREE, ABSENT):
            return
        self.tested += 1
        self.parents += height
        if seen.state == FREE and seen.height > 0:
            self.found += 1
            self.heights += seen.height
        predicted = snr * self.line.ratio
        self.s_max = predicted if self.s_max is None else max(self.s_max, predicted)

    def reading(self) -> SeriesReading:
        if not self.pooled:
            return SeriesReading(0, why=WHY_NO_FILE_AT_SNR)
        if not self.tested or not self.parents > 0:
            return SeriesReading(self.pooled, why=WHY_UNTESTABLE)
        main = (
            self.ratio_main
            if self.ratio_main is not None and self.ratio_main > 0
            else self.line.ratio
        )
        return SeriesReading(
            self.pooled,
            self.tested,
            self.found,
            self.heights / (self.parents * self.line.ratio),
            self.heights / (self.parents * main),
            self.s_max,
        )


def read_series(
    line: Line,
    files: Sequence[tuple[float, float | None, Seen | None]],
    ratio_main: float | None = None,
) -> SeriesReading:
    """A line read along a series (:class:`SeriesPool`).

    :param files: Per file of the series, the parent's height and S/N, and
        what the file holds at the line (None where it was not read).
    """
    pool = SeriesPool(line, ratio_main)
    for height, snr, seen in files:
        pool.add(height, snr, seen)
    return pool.reading()


# --- The fact ---------------------------------------------------------------------------


#: What a judged line came to.
IN_BAND = "in_band"
NOT_FOUND = "absent"
ABOVE = "above_band"
BELOW = "below_band"


def judge(
    reading: SeriesReading, line: Line, bands: Bands, eff: Mapping[str, float]
) -> tuple[bool, str | None, Judging | None]:
    """Whether a series reading is in band, what it came to, and the band
    that judged it; (False, None, None) for an untestable one."""
    if not reading.testable or reading.s_max is None:
        return False, None, None
    judging = judging_band(bands, line, reading.s_max, eff)
    r, r_main = reading.r or 0.0, reading.r_main or 0.0
    if r > 0 and judging.band.holds(r, r_main):
        return True, IN_BAND, judging
    if r == 0:
        return False, NOT_FOUND, judging
    return False, ABOVE if _log(r) > judging.band.hi else BELOW, judging


def carbon_range(
    reading: SeriesReading,
    line: Line,
    bands: Bands,
    eff: Mapping[str, float],
    n_c: float | None,
    n_max: int | None = None,
) -> list[int]:
    """The carbon counts nC' the observed 13C reading of an ion of ``n_c``
    carbons admits, sorted (the module's docstring); [] without a positive
    count or a testable, positive reading. Counts 1 to ``n_max`` (by default
    :data:`C_RANGE_TIMES` nC + :data:`C_RANGE_PLUS`) are tried."""
    try:
        n = int(round(float(n_c)))
    except (TypeError, ValueError):
        return []
    if n <= 0 or not reading.testable or not (reading.r or 0.0) > 0:
        return []
    r = float(reading.r)
    r_main = float(reading.r_main or r)
    s0 = float(reading.s_max)
    judged = judging_band(bands, line, s0, eff).band
    out = []
    for k in range(1, (n_max or C_RANGE_TIMES * n + C_RANGE_PLUS) + 1):
        scaled = (r * n / k, r_main * n / k)
        ok = judged.holds(*scaled)
        s_k = s0 * k / n
        if not ok and s_k >= SNR:
            ok = judging_band(bands, line, s_k, eff).band.holds(*scaled)
        if ok:
            out.append(k)
    return out


def range_text(counts: Iterable[int]) -> str:
    """``11-16`` for a run of counts, ``13`` for one, ``8-10,12`` with a gap,
    ``''`` for none."""
    values = sorted({int(k) for k in counts})
    runs, start = [], None
    for index, k in enumerate(values):
        if start is None:
            start = k
        if index + 1 == len(values) or values[index + 1] != k + 1:
            runs.append(f"{start}" if start == k else f"{start}-{k}")
            start = None
    return ",".join(runs)


def resolved(counts: Iterable[int], n_c: float | None) -> bool:
    """Whether the admitted carbon range is exactly {nC}."""
    try:
        return sorted({int(k) for k in counts}) == [int(round(float(n_c)))]
    except (TypeError, ValueError):
        return False


def series_matched(judged: Iterable[tuple[Line, bool]]) -> tuple[set[str], list[str]]:
    """The elements and line labels the series test gives: each line in band
    gives its elements, C from :data:`C13_LABEL` alone; a line only 13C makes
    is listed only where that passes."""
    passed = [line for line, ok in judged if ok]
    c13 = any(line.label == C13_LABEL for line in passed)
    elements: set[str] = {"C"} if c13 else set()
    labels: list[str] = []
    for line in passed:
        if line.carbon_only:
            if c13:
                labels.append(line.label)
            continue
        elements.update(element for element in line.elements if element != "C")
        labels.append(line.label)
    return elements, labels


def line_entry(
    line: Line,
    reading: SeriesReading,
    ok: bool,
    what: str | None,
    judging: Judging | None,
    ratio_main: float | None,
) -> dict:
    """A line's series reading as a record keeps it."""
    out: dict = {
        "label": line.label,
        "ratio": _round(line.ratio, 6),
        "pooled": reading.pooled,
    }
    if ratio_main is not None and abs(ratio_main - line.ratio) > 1e-9:
        out["ratio_main"] = _round(ratio_main, 6)
    if not reading.testable:
        out["why"] = reading.why
        out["in_band"] = False
        return out
    out.update(
        tested=reading.tested,
        found=reading.found,
        r=_round(reading.r),
        r_main=_round(reading.r_main),
        s_max=_round(reading.s_max, 2),
        in_band=ok,
        outcome=what,
    )
    if judging is not None:
        out["band"] = judging.to_json()
    return out


# --- The 13C gate -------------------------------------------------------------------------


@dataclass(frozen=True)
class GateBand:
    """A run's own 13C band, log measured over predicted; not calibrated
    under :data:`BAND_MIN_N` points."""

    n: int
    median: float | None = None
    lo: float | None = None
    hi: float | None = None
    rsd: float | None = None

    @property
    def calibrated(self) -> bool:
        return self.lo is not None and self.hi is not None

    def to_json(self) -> dict:
        out: dict = {"points": self.n, "calibrated": self.calibrated}
        if self.calibrated:
            out.update(
                lo=_round(math.exp(self.lo)),
                hi=_round(math.exp(self.hi)),
                median=_round(math.exp(self.median)),
                rsd=_round(self.rsd),
            )
        return out


def gate_band(points: Iterable[float]) -> GateBand:
    """The run's own 13C band from its points (the module's docstring)."""
    values = np.asarray(
        [p for p in points if p is not None and math.isfinite(p)], dtype=float
    )
    n = int(values.size)
    if n < BAND_MIN_N:
        return GateBand(n)
    median, rsd = _robust(values)
    if n >= GATE_FULL_N:
        lo = min(float(np.quantile(values, GATE_Q[0])), median - GATE_FULL_K * rsd)
        hi = max(float(np.quantile(values, GATE_Q[1])), median + GATE_FULL_K * rsd)
    else:
        lo, hi = median - GATE_K * rsd, median + GATE_K * rsd
    return GateBand(n, median, lo, hi, rsd)


def c13_record(records: Sequence[LineRecord]) -> LineRecord | None:
    """The record of a reading's 13C line, where it has one."""
    return next((r for r in records if r.line.label == C13_LABEL), None)


def _tested(record: LineRecord) -> list[tuple]:
    """The files a 13C line is tested in: testable at the gate and the S/N,
    where it is free or absent."""
    return [p for p in record.per if p[3] and p[5].state in (FREE, ABSENT)]


def gate_point(record: LineRecord, nmin: int) -> float | None:
    """A committed reading's 13C point, from its line judged with no
    efficiency: the median log measured over predicted of its files where the
    line is there, where it is tested in at least ``nmin`` files and there in
    half of them; None otherwise."""
    tested = _tested(record)
    there = [p for p in tested if p[5].state == FREE and p[5].height > 0 and p[4] > 0]
    if len(tested) < nmin or not there or len(there) < 0.5 * len(tested):
        return None
    return float(statistics.median(math.log(p[5].height / p[4]) for p in there))


def gate_verdict(
    record: LineRecord | None, band: GateBand, eff_c: float, nmin: int
) -> dict:
    """The 13C gate of a reading, from its 13C line judged with the run's
    efficiency: in a tested file the line is in band where it is there and,
    with the run's own band, its raw ratio (the efficiency undone) lies in
    it; else where it lies in ``line_tests.BAND`` of the corrected
    prediction. A fact in :data:`~mascope_tools.composition.line_tests.MATCH_FRAC`
    of at least ``nmin`` tested files."""
    if record is None:
        return {"fact": False, "why": WHY_NO_LINE}
    tested = _tested(record)
    source = GATE_OWN if band.calibrated else GATE_FIXED
    in_band = 0
    for p in tested:
        height, expected = p[5].height, p[4]
        if p[5].state != FREE or not height > 0 or not expected > 0:
            continue
        if band.calibrated:
            in_band += band.lo <= math.log(height * eff_c / expected) <= band.hi
        else:
            in_band += BAND[0] * expected <= height <= BAND[1] * expected
    out: dict = {"source": source, "tested": len(tested), "in_band": in_band}
    if len(tested) < nmin:
        return {"fact": False, "why": WHY_FEW_FILES, **out}
    return {"fact": in_band / len(tested) >= MATCH_FRAC, **out}


def c13_gate(
    readings: Sequence[tuple[Sequence[Line], Sequence[FileLines]]],
    eff: Mapping[str, float],
    nmin: int,
) -> tuple[GateBand, list[dict]]:
    """The run's own 13C band over its committed readings, and each one's
    13C gate (:func:`gate_verdict`), in their order.

    :param readings: Each committed reading's lines and files.
    :param eff: The run's line efficiency per element.
    :param nmin: The tested files a fact needs.
    """
    own = [
        (
            [line for line in lines if line.label == C13_LABEL and line.mode == FULL],
            files,
        )
        for lines, files in readings
    ]
    points = []
    for lines, files in own:
        record = c13_record(judge_lines(lines, files, {}))
        point = None if record is None else gate_point(record, nmin)
        if point is not None:
            points.append(point)
    band = gate_band(points)
    eff_c = float(eff.get("C", 1.0))
    return band, [
        gate_verdict(c13_record(judge_lines(lines, files, eff)), band, eff_c, nmin)
        for lines, files in own
    ]


def thresholds() -> dict:
    """The constants, as a record names them."""
    return {
        "snr": SNR,
        "bins": list(BIN_NAMES),
        "band_min_n": BAND_MIN_N,
        "band_min_rsd": BAND_MIN_RSD,
        "band_k": BAND_K,
        "fixed_band": list(BAND),
        "gate_k": GATE_K,
        "gate_full_n": GATE_FULL_N,
        "gate_full_k": GATE_FULL_K,
        "gate_q": list(GATE_Q),
        "match_frac": MATCH_FRAC,
    }


__all__ = [
    "BINS",
    "BIN_NAMES",
    "Band",
    "Bands",
    "C13_LABEL",
    "C13_OPEN",
    "GateBand",
    "Judging",
    "SNR",
    "SeriesPool",
    "SeriesReading",
    "band_of",
    "c13_gate",
    "c13_record",
    "calibrate",
    "carbon_range",
    "gate_band",
    "gate_point",
    "gate_verdict",
    "in_scope",
    "judge",
    "judging_band",
    "line_entry",
    "range_text",
    "read_series",
    "resolved",
    "series_matched",
    "snr_bin",
    "thresholds",
]
