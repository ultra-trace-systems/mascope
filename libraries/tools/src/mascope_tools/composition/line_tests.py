"""A reading's isotope lines over its files, and the tests they set: facts.

The reference engine judges a reading, and each of its competitors, on the
isotope lines it predicts, probed in every file the reading was seen in
(peaky ``v0.11.0b1``, ``docs/EVIDENCE_LEVELS.md`` section 5.3; its
``assignment/levels/lines.py``). This module is the pure half of that model,
written from the contract's description with its constants: which lines a
reading predicts that a file can test, what one file's reading of a line comes
to, the run's line efficiency per element, and the tests (a), (b), (c) and (k)
with the matched elements. It reads what the caller found in each file
(:class:`Seen`) and decides nothing on a tier or a level: the identification
level reads the facts (MAS-1634).

The lines
---------

A reading's lines (:func:`lines_of`) are its predicted envelope as the file
resolves it, each merged line once, named by its main member
(``line_model.predict_resolved_isotopes``): its substitutions, its elements,
its share of the reading's own line and its offset from it. A line tests
something only where its substitutions are of :data:`ALLOWED_ISO`, it adds at
most :data:`MAX_D13C` 13C, it lies one to :data:`MAX_NOMINAL` nominal mass
units off, and it is not an 18O line of an ion carrying bromine or chlorine,
whose M+2 their lines fill. The labelled reagent's 14N impurity line of an
ion carrying the label (:data:`REAGENT_14N`) is a line too. On a TOF a line
tests something only where 34S, 37Cl or 81Br make it and it reaches
:data:`MAJOR_RATIO` of the anchor, and gives its element only where 37Cl or
81Br make it at :data:`TOF_FACT_RATIO` or more (section 1.3): Mascope's
merged line names its main member, which stands for the share the contract
reads.

One file
--------

A line is **testable** in a file (:func:`judge_line`) where its predicted
height, the anchor's times its share times the run's efficiency of its
elements, reaches :data:`DET_X` times the file's height gate
(:data:`DET_X_MINOR` for 15N, 18O and a line of two substitutions or more),
and, where the file gives the anchor's S/N, the line's predicted S/N
reaches :data:`DET_SNR`. The S/N condition binds the contradictions only: the
matched elements count every file at the gate, but for a line only 13C makes
on an Orbitrap, whose miss counts only at :data:`DET_SNR`. The file's height
gate is the reference's at its defaults: the 1st percentile of its peaks'
heights (:func:`height_gate`).

What the file holds there (:class:`Seen`) is ``free`` (a peak no other
reading holds), ``occupied`` (another reading's own line, a reagent's, or
another reading's isotope line), ``shadowed`` (only artifacts there, or
nothing but a peak at least :data:`SHADOW_FRAC` of the line's height within
:data:`SHADOW_FWHM` widths), ``absent``, or ``offscan`` (within
:data:`SCAN_MARGIN_DA` of the scan's edge, where the line is testable at
nothing, the run's efficiency included). A free peak is **in band** at
:data:`BAND` of its predicted height; it is too high or too low otherwise.
A too-high line counts against the reading only where the run hung the peak
on it as its own line; a line under :data:`MAJOR_RATIO` of the anchor tests
by its absence only; an occupant in band is the line present, neither bad nor
matched, one above it leaves the file untested, and one below it is too low
(:func:`outcome`). The 14N line is present at half its prediction and more,
matched only on the reading's own line.

The tests
---------

- **(a)** (:func:`contradiction_a`): a line absent, too high or too low in at least
  :data:`ABSENT_FRAC` of at least ``nmin`` testable files (:data:`NMIN_FILES`
  on a batch, :data:`NMIN_ONE_FILE` on a source of one file).
- **(b)** (:func:`contradiction_b`): another candidate's in-band line, in at least
  ``nmin`` files and :data:`ABSENT_FRAC` of those that test it, at which this
  one predicts nothing comparable: the line over :data:`B_FACTOR` times what
  it predicts there, or over :data:`B_FACTOR_COMMITTED` times where the line
  is the committed reading's. A candidate its own (a) or (c) refutes vouches
  for nothing.
- **(c)** (:func:`contradiction_c`): the observed carbon count, rule C's where the
  batch read it, else the files' own 13C lines (:func:`per_file_carbon`),
  off the candidate's by more than max(1.5, 0.25 nC, 3 se). None is read on
  a TOF, of an ion-only pair, or of a 14N nitrate cluster beside its labelled
  sibling (:func:`no_carbon`).
- **(k)** (:func:`contradiction_k`): on a labelled-nitrate run, a reading that can
  only be a 14N ``[M+NO3]-`` cluster implies its 15N twin
  :data:`D15N_TWIN` above, at the file's twin ratio (:func:`twin_ratio`);
  absent or too low in :data:`ABSENT_FRAC` of the files.

A line in band in :data:`MATCH_FRAC` of at least ``nmin`` testable files
gives its elements as **matched** (:func:`matched`); they are the neutral's
only where the neutral carries them (:func:`split_elements`): the 81Br line
of a bromide cluster is the adduct's.

**The line efficiency** (:func:`efficiency`): per element, the median of
seen / predicted of the committed readings' single-element lines that are
free in half of at least ``nmin`` files, over at least :data:`EFF_MIN_PAIRS`
readings, clipped to :data:`EFF_CLIP`.

Where Mascope reads differently, the caller says so: the position window is
the run's match window, a line's span is its merged centroid, the contract's
reach to a displaced line and its ringing zone are not read, and no reading
is refuted while the files are read.

References: isotope abundances, the IUPAC values as ``pyteomics`` carries them
(Meija et al., Pure Appl. Chem. 2016, 88, 293); isotope patterns as evidence
of the elements, Kind & Fiehn, BMC Bioinformatics 2007, 8, 105 (rule 4); the
13C carbon count, McLafferty & Turecek, Interpretation of Mass Spectra, 4th
ed. 1993, ch. 2.
"""

from __future__ import annotations

import math
import re
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from mascope_tools.composition.batch_vetoes import (
    C_EXEMPT_14N,
    C_MIN_13C_SHARE,
    C_MIN_SNR13,
    C_OCC_MAX,
    C_TOL_ABS,
    C_TOL_REL,
    C_TOL_SE,
    R13C,
    CarbonSpectrum,
    c13_share,
    ion_counts,
    read_carbon_count,
)


# --- The constants (the contract's section 11) ---------------------------------

#: Testable files a test needs: on a batch, and on a source of one file.
NMIN_FILES = 3
NMIN_ONE_FILE = 1

#: A line is testable at this many times the file's height gate; a 15N or 18O
#: line, or one of two substitutions or more, at :data:`DET_X_MINOR`.
DET_X = 3.0
DET_X_MINOR = 5.0

#: ... and, where the file gives the anchor's S/N, at this predicted line S/N
#: for a contradiction.
DET_SNR = 10.0

#: The single substitutions that keep :data:`DET_X`.
DET_SINGLE_ISO = frozenset({"13C", "37Cl", "81Br", "34S", "29Si", "30Si"})

#: A line is in band between these multiples of its predicted height.
BAND = (0.5, 2.0)

#: A line within this many Da of the scan's edge is untestable.
SCAN_MARGIN_DA = 0.5

#: Where nothing stands in a line's window, a peak at least
#: :data:`SHADOW_FRAC` of its predicted height within :data:`SHADOW_FWHM`
#: widths of it shadows it; a 37Cl line's within :data:`CL37_NEIGHBOUR_FWHM`.
SHADOW_FWHM = 1.5
SHADOW_FRAC = 0.5
CL37_NEIGHBOUR_FWHM = 1.0

#: A line at this share of the anchor or more may test by its height; a
#: fainter one by its absence only.
MAJOR_RATIO = 0.03

#: The substitutions a testable line may carry, and the element of each.
ALLOWED_ISO = frozenset({"13C", "15N", "18O", "34S", "37Cl", "81Br", "29Si", "30Si"})
ISO_ELEMENT = {
    "13C": "C",
    "2H": "H",
    "15N": "N",
    "17O": "O",
    "18O": "O",
    "33S": "S",
    "34S": "S",
    "37Cl": "Cl",
    "81Br": "Br",
    "29Si": "Si",
    "30Si": "Si",
}

#: A line below this share of the anchor is no line.
MIN_LINE_RATIO = 1e-5

#: A testable line lies one to this many nominal Da off, and adds at most
#: :data:`MAX_D13C` 13C.
MAX_NOMINAL = 6
MAX_D13C = 2

#: On a TOF: the substitutions a testable line's main member carries, and
#: those that give a matched element at :data:`TOF_FACT_RATIO` of the anchor.
TOF_HEAVY_ISO = frozenset({"34S", "37Cl", "81Br"})
TOF_HALO_ISO = frozenset({"37Cl", "81Br"})
TOF_FACT_RATIO = 0.25

#: The labelled reagent's 14N impurity line, as Mascope's envelope names it,
#: and its mode.
LABEL_14N = "14N"
FULL = "full"
REAGENT_14N = "reagent14N"

#: Tests (a), (b), (k): the share of the testable files; a matched line's.
ABSENT_FRAC = 0.8
MATCH_FRAC = 0.5

#: Test (b): nothing comparable is over this many times what a candidate
#: predicts there, over :data:`B_FACTOR_COMMITTED` where the line is in band
#: for the committed reading; only lines at :data:`B_MIN_RATIO` of the anchor
#: or more vouch (the 14N line aside). A file says nothing where the anchor is
#: under the gate, the line under :data:`B_LINE_GATE_X` of it, or the line
#: within :data:`B_SHOULDER_FWHM` widths of a peak :data:`B_SHOULDER_X` times
#: taller; another candidate's lines within :data:`B_SAME_LINE_FWHM` widths
#: are "there".
B_FACTOR = 4.0
B_FACTOR_COMMITTED = BAND[1]
B_MIN_RATIO = 0.04
B_LINE_GATE_X = 1.0
B_SHOULDER_FWHM = 2.0
B_SHOULDER_X = 3.0
B_SAME_LINE_FWHM = 1.0

#: Test (k): the 15N twin's spacing, and a file's twin ratio: the
#: :data:`TWIN_Q` quantile of 15N / 14N over at least :data:`TWIN_MIN_PAIRS`
#: neutrals whose 14N cluster is :data:`TWIN_BRIGHT_X` times the gate.
D15N_TWIN = 0.99703
TWIN_Q = 0.10
TWIN_MIN_PAIRS = 3
TWIN_BRIGHT_X = 10.0
NITRATE_14N = "[M+NO3]-"
NITRATE_15N = "[M+^NO3]-"

#: The line efficiency: clipped to this, over this many readings, each free
#: in :data:`EFF_SEEN` of its testable files.
EFF_CLIP = (0.25, 1.0)
EFF_MIN_PAIRS = 3
EFF_SEEN = 0.5

#: A file's height gate: this percentile of its peaks' heights.
EDGE_PERCENTILE = 1.0

#: Test (c) from the files' own 13C lines: a file counts where the 13C line
#: is predicted at :data:`C_KDL` times the gate, and its slot is read within
#: :data:`C_SLOT_PPM` of it.
C_KDL = 5.0
C_SLOT_PPM = 3.0

#: What a file holds at a line.
FREE = "free"
OCCUPIED = "occupied"
SHADOWED = "shadowed"
ABSENT = "absent"
OFFSCAN = "offscan"

#: What one file's reading of a line comes to (:func:`outcome`).
OK = "ok"
OCC = "occ"
ABS = "abs"
HI = "hi"
LO = "lo"
BAD = (ABS, HI, LO)

#: Why a line is not testable in a file.
NOT_DETECTABLE = "under_gate"
NOT_SNR = "under_snr"

#: Where the observed carbon count came from.
CARBON_RULE_C = "rule_c"
CARBON_PER_FILE = "per_file"

#: Why the reference reads no carbon count of a reading at all, so (c)
#: tests nothing at its peak (its ``carbon_counts``): on a TOF, whose 13C
#: line is blended with the +H homologue; of an ion-only pair, outside rule
#: C's scope; of a 14N nitrate cluster on a run that also clusters on the
#: labelled nitrate, whose 13C slot sits 6.32 mDa above the taller 15N
#: sibling's line, where rule C read no count of it.
NO_CARBON_TOF = "tof"
NO_CARBON_ION_ONLY = "ion_only"
NO_CARBON_14N = C_EXEMPT_14N


def _finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(float(value), digits)


# --- The lines --------------------------------------------------------------------

_TOKEN = re.compile(r"^(\d+)([A-Z][a-z]?)(\d*)$")


def substitutions(label: str) -> dict[str, int] | None:
    """A line's substitutions, read off Mascope's label (``13C2+81Br``);
    None for a label that is no substitution (``M0``)."""
    out: dict[str, int] = {}
    for token in str(label).split("+"):
        match = _TOKEN.match(token.strip())
        if match is None:
            return None
        isotope = f"{match.group(1)}{match.group(2)}"
        out[isotope] = out.get(isotope, 0) + int(match.group(3) or 1)
    return out or None


@dataclass(frozen=True)
class Line:
    """One predicted line of a reading.

    :ivar label: Mascope's name of it, its main member's (``13C2+81Br``).
    :ivar isotopes: Its substitutions.
    :ivar elements: The elements they are of.
    :ivar ratio: Its predicted share of the reading's own line.
    :ivar offset: Its m/z less the reading's own line's.
    :ivar nominal: How many mass units off it lies.
    :ivar mode: :data:`FULL`, or :data:`REAGENT_14N` for the labelled
        reagent's impurity line.
    :ivar testable: Whether it can test anything (the module's docstring).
    :ivar det_x: The multiple of the height gate it is testable at.
    :ivar fact: Whether it can give a matched element (a TOF's halogen lines
        alone; every line elsewhere).
    """

    label: str
    isotopes: Mapping[str, int]
    elements: tuple[str, ...]
    ratio: float
    offset: float
    nominal: int
    mode: str = FULL
    testable: bool = True
    det_x: float = DET_X
    fact: bool = True

    @property
    def major(self) -> bool:
        return self.ratio >= MAJOR_RATIO

    @property
    def carbon_only(self) -> bool:
        """Whether only 13C makes it (``13C``, ``13C2``)."""
        return self.mode == FULL and set(self.isotopes) == {"13C"}

    def to_json(self) -> dict:
        """The line as a record keeps it: what its name does not say."""
        out: dict = {
            "label": self.label,
            "ratio": round(self.ratio, 6),
            "offset": round(self.offset, 5),
        }
        if self.nominal != int(round(self.offset)):
            out["nominal"] = self.nominal
        if not self.fact and self.mode == FULL:
            out["fact"] = False
        return out

    @classmethod
    def from_json(cls, record: Mapping) -> Line | None:
        """A line a record kept (:meth:`to_json`); None for one it cannot
        read. Only testable lines are kept."""
        ratio, offset = _finite(record.get("ratio")), _finite(record.get("offset"))
        shape = _shape(str(record.get("label") or ""))
        if ratio is None or offset is None or shape is None:
            return None
        isotopes, elements, det_x, mode = shape
        return cls(
            str(record["label"]),
            isotopes,
            elements,
            ratio,
            offset,
            int(record.get("nominal", round(offset))),
            mode=mode,
            det_x=det_x,
            fact=mode == FULL and record.get("fact") is not False,
        )


def _shape(label: str) -> tuple[dict[str, int], tuple[str, ...], float, str] | None:
    """What a line's name says of it: its substitutions, their elements, the
    multiple of the gate it is testable at, and its mode. The 14N name is the
    labelled reagent's impurity line: a natural line is never 14N's."""
    if label == LABEL_14N:
        return {}, ("^N",), DET_X, REAGENT_14N
    isotopes = substitutions(label)
    if isotopes is None:
        return None
    elements = tuple(sorted({ISO_ELEMENT[i] for i in isotopes if i in ISO_ELEMENT}))
    single = sum(isotopes.values()) == 1 and set(isotopes) <= DET_SINGLE_ISO
    return isotopes, elements, DET_X if single else DET_X_MINOR, FULL


def _line(
    label: str,
    ratio: float,
    offset: float,
    units: int,
    counts: Mapping[str, int],
    tof: bool,
) -> Line | None:
    nominal = int(round(offset * units))
    shape = _shape(label)
    if shape is None or ratio < MIN_LINE_RATIO:
        return None
    isotopes, elements, det_x, mode = shape
    if mode == REAGENT_14N:
        if counts.get("^N", 0) <= 0:
            return None
        return Line(label, {}, elements, ratio, offset, nominal, mode=mode, fact=False)
    halogen = any(counts.get(element, 0) for element in ("Br", "Cl"))
    testable = (
        set(isotopes) <= ALLOWED_ISO
        and isotopes.get("13C", 0) <= MAX_D13C
        and not ("18O" in isotopes and halogen)
        and 0 < abs(nominal) <= MAX_NOMINAL
    )
    fact = True
    if tof:
        testable = (
            testable
            and abs(nominal) >= 2
            and bool(set(isotopes) & TOF_HEAVY_ISO)
            and ratio >= MAJOR_RATIO
        )
        fact = (
            testable and bool(set(isotopes) & TOF_HALO_ISO) and ratio >= TOF_FACT_RATIO
        )
    return Line(
        label,
        isotopes,
        elements,
        float(ratio),
        float(offset),
        nominal,
        testable=testable,
        det_x=det_x,
        fact=fact,
    )


def lines_of(
    mzs: Sequence[float],
    shares: Sequence[float],
    labels: Sequence[str],
    counts: Mapping[str, int],
    *,
    charge: int = 1,
    tof: bool = False,
) -> list[Line]:
    """A reading's lines from its predicted envelope, its own line first.

    :param mzs: The envelope's m/z, the reading's own line first.
    :param shares: Each line's share of the own line.
    :param labels: Each line's name.
    :param counts: The ion's element counts (``^N`` for the label).
    :param charge: The ion's charge: a line's nominal shift is in mass units.
    :param tof: Whether the file is a TOF's (the module's docstring).
    :return: Every line but the own one, testable or not.
    """
    if len(mzs) < 2:
        return []
    base = float(mzs[0])
    units = abs(int(charge)) or 1
    out = []
    for index in range(1, len(mzs)):
        line = _line(
            str(labels[index]),
            float(shares[index]),
            float(mzs[index]) - base,
            units,
            counts,
            tof,
        )
        if line is not None:
            out.append(line)
    return out


# --- One file ---------------------------------------------------------------------


def height_gate(heights: Sequence[float]) -> float | None:
    """A file's height gate: the :data:`EDGE_PERCENTILE` percentile of its
    peaks' positive heights (the reference's noise edge, the gate at its
    default multiple of one); None for none."""
    values = np.asarray([h for h in heights if _finite(h) and h > 0], dtype=float)
    if not values.size:
        return None
    return float(np.percentile(values, EDGE_PERCENTILE))


@dataclass(frozen=True)
class Seen:
    """What one file holds where a line should be.

    :ivar state: :data:`FREE`, :data:`OCCUPIED`, :data:`SHADOWED`,
        :data:`ABSENT` or :data:`OFFSCAN`.
    :ivar height: The peak read as the line's height; 0 where none.
    :ivar offset: Its m/z less the reading's own line's; None where none.
    :ivar own_line: Whether the run hung that peak on this reading as its line.
    :ivar shoulder: Whether it sits within :data:`B_SHOULDER_FWHM` widths of
        a peak :data:`B_SHOULDER_X` times taller.
    """

    state: str
    height: float = 0.0
    offset: float | None = None
    own_line: bool = False
    shoulder: bool = False

    def to_json(self) -> dict:
        out: dict = {"state": self.state}
        if self.state in (FREE, OCCUPIED):
            out["height"] = round(self.height, 3)
            if self.offset is not None:
                out["peak_offset"] = round(self.offset, 5)
            if self.own_line:
                out["own_line"] = True
            if self.shoulder:
                out["shoulder"] = True
        return out

    @classmethod
    def from_json(cls, record: Mapping) -> Seen:
        return cls(
            state=str(record.get("state") or ABSENT),
            height=_finite(record.get("height")) or 0.0,
            offset=_finite(record.get("peak_offset")),
            own_line=bool(record.get("own_line")),
            shoulder=bool(record.get("shoulder")),
        )


def pack(line: Line, seen: Seen) -> list:
    """A line and one file's reading of it, as a competitor's record keeps
    them: ``[label, ratio, offset, state]``, then the peak's height and
    offset where one was read, and ``o`` (the run's own line of the reading),
    ``s`` (a shoulder), ``n`` (no fact) where they hold."""
    out: list = [line.label, round(line.ratio, 6), round(line.offset, 5), seen.state]
    flags = "".join(
        flag
        for flag, holds in (
            ("o", seen.own_line),
            ("s", seen.shoulder),
            ("n", not line.fact and line.mode == FULL),
        )
        if holds
    )
    if seen.state in (FREE, OCCUPIED) or flags:
        out += [
            round(seen.height, 3),
            None if seen.offset is None else round(seen.offset, 5),
        ]
    if flags:
        out.append(flags)
    return out


def unpack(entry: Sequence) -> tuple[Line, Seen] | None:
    """A line and its reading :func:`pack` kept; None for one it cannot
    read."""
    if not isinstance(entry, (list, tuple)) or len(entry) < 4:
        return None
    flags = str(entry[6]) if len(entry) > 6 else ""
    line = Line.from_json(
        {
            "label": entry[0],
            "ratio": entry[1],
            "offset": entry[2],
            **({"fact": False} if "n" in flags else {}),
        }
    )
    if line is None:
        return None
    seen = Seen(
        str(entry[3]),
        _finite(entry[4]) or 0.0 if len(entry) > 4 else 0.0,
        _finite(entry[5]) if len(entry) > 5 else None,
        "o" in flags,
        "s" in flags,
    )
    return line, seen


@dataclass(frozen=True)
class FileLines:
    """One file's reading of a candidate's lines.

    :ivar sample: The file.
    :ivar height: The reading's own line's height there.
    :ivar snr: Its S/N, None where the file gives none.
    :ivar gate: The file's height gate.
    :ivar fwhm_mz: The peak width at the reading's line, in m/z; None unknown.
    :ivar tol_mz: The position window at it, in m/z.
    :ivar seen: What the file holds at each line, by label; a line the file
        did not read (under its gate there and not found) is missing.
    """

    sample: str
    height: float
    snr: float | None
    gate: float
    fwhm_mz: float | None = None
    tol_mz: float = 0.0
    seen: Mapping[str, Seen] = field(default_factory=dict)


def expected_height(line: Line, height: float, eff: Mapping[str, float]) -> float:
    """A line's predicted height: the anchor's times its share times the
    run's efficiency of its elements (the lowest of them)."""
    factor = min((eff.get(element, 1.0) for element in line.elements), default=1.0)
    return height * line.ratio * factor


def detectable(line: Line, f: FileLines, expected: float) -> tuple[bool, bool]:
    """Whether a line is testable in a file: at the gate, and at the gate and
    the S/N a contradiction asks."""
    at_x = expected >= line.det_x * f.gate
    snr_ok = not (
        f.snr is not None and f.height > 0 and f.snr * expected / f.height < DET_SNR
    )
    return at_x, at_x and snr_ok


def outcome(line: Line, seen: Seen, expected: float) -> tuple[str | None, bool]:
    """One file's result for a line: :data:`OK`, :data:`OCC` (an occupant in
    band: there, neither bad nor matched), :data:`ABS`, :data:`HI`, :data:`LO`
    or None (untested there); and whether it is in band."""
    state, observed = seen.state, seen.height
    if state in (SHADOWED, OFFSCAN):
        return None, False
    if line.mode == REAGENT_14N:
        there = expected > 0 and observed >= BAND[0] * expected
        ok = state == FREE and there and seen.own_line
        if ok:
            return OK, True
        if state in (FREE, OCCUPIED) and there:
            return OCC, False
        return (ABS if state == ABSENT else LO), False
    ok = (
        state == FREE
        and expected > 0
        and BAND[0] * expected <= observed <= BAND[1] * expected
    )
    if state == OCCUPIED:
        if observed > BAND[1] * expected:
            return None, False
        if observed >= BAND[0] * expected:
            return OCC, False
        return (LO if line.major else None), False
    if ok:
        return OK, True
    if state == ABSENT:
        return ABS, False
    high = observed > BAND[1] * expected
    if high and not (seen.own_line and line.major):
        return None, False
    if not line.major:
        return None, False
    return (HI if high else LO), False


@dataclass
class LineRecord:
    """A line judged over a candidate's files.

    :ivar n_det: Files testable at the gate and the S/N.
    :ivar counts: Of those, each outcome's files.
    :ivar n_test_x: Files testable at the gate alone, as the matched elements
        count them; ``n_ok_x`` those in band.
    :ivar per: Per file: its sample, outcome, in band, testable at the gate
        and the S/N, predicted height and seen.
    """

    line: Line
    n_det: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    n_test_x: int = 0
    n_ok_x: int = 0
    per: list[tuple] = field(default_factory=list)

    @property
    def n_test(self) -> int:
        return sum(self.counts.values())

    @property
    def n_bad(self) -> int:
        return sum(self.counts.get(kind, 0) for kind in BAD)

    @property
    def n_ok(self) -> int:
        return self.counts.get(OK, 0)


def judge_line(
    line: Line,
    files: Sequence[FileLines],
    eff: Mapping[str, float],
    *,
    orbitrap: bool = True,
) -> LineRecord:
    """A line over a candidate's files (the module's docstring). A file the
    line lies off the scan of is testable at nothing."""
    record = LineRecord(line, counts={kind: 0 for kind in (OK, OCC, *BAD)})
    miss_needs_snr = orbitrap and line.carbon_only
    for f in files:
        seen = f.seen.get(line.label)
        if seen is None:
            continue
        expected = expected_height(line, f.height, eff)
        # A file the line lies off the scan of tests nothing: not even the
        # run's efficiency reads it.
        at_x, det = (
            detectable(line, f, expected) if seen.state != OFFSCAN else (False, False)
        )
        kind, ok = outcome(line, seen, expected)
        record.per.append((f, kind, ok, det, expected, seen))
        if at_x and kind and (kind == OK or det or not miss_needs_snr):
            record.n_test_x += 1
            record.n_ok_x += kind == OK
        if det:
            record.n_det += 1
            if kind:
                record.counts[kind] += 1
    return record


def judge_lines(
    lines: Sequence[Line],
    files: Sequence[FileLines],
    eff: Mapping[str, float],
    *,
    orbitrap: bool = True,
) -> list[LineRecord]:
    """Every testable line of a candidate over its files."""
    return [
        judge_line(line, files, eff, orbitrap=orbitrap)
        for line in lines
        if line.testable
    ]


# --- The tests ----------------------------------------------------------------------


def contradiction_a(records: Sequence[LineRecord], nmin: int) -> list[dict]:
    """(a): each line bad in :data:`ABSENT_FRAC` of at least ``nmin``
    testable files, with what it was and the files."""
    out = []
    for r in records:
        if r.n_test >= nmin and r.n_test and r.n_bad / r.n_test >= ABSENT_FRAC:
            absent, high, low = (r.counts.get(kind, 0) for kind in BAD)
            what = (
                "absent"
                if absent >= max(high, low)
                else "too high"
                if high >= low
                else "too low"
            )
            out.append(
                {
                    "line": r.line.label,
                    "ratio": round(r.line.ratio, 6),
                    "what": what,
                    "bad": r.n_bad,
                    "tested": r.n_test,
                }
            )
    return out


def matched(records: Sequence[LineRecord], nmin: int) -> tuple[set[str], list[str]]:
    """The matched elements and the labels of the lines that give them: in
    band in :data:`MATCH_FRAC` of at least ``nmin`` files testable at the gate.
    The 14N line's label counts, its element does not."""
    elements: set[str] = set()
    labels: list[str] = []
    for r in records:
        if r.n_test_x >= nmin and r.n_ok_x / r.n_test_x >= MATCH_FRAC:
            if r.line.mode != REAGENT_14N and r.line.fact:
                elements.update(r.line.elements)
            labels.append(r.line.label)
    return elements, labels


def split_elements(
    elements: set[str], neutral_counts: Mapping[str, int]
) -> dict[str, list[str]]:
    """Matched elements, the neutral's where it carries them, else the
    adduct's."""
    return {
        "neutral": sorted(e for e in elements if neutral_counts.get(e, 0) > 0),
        "adduct": sorted(e for e in elements if not neutral_counts.get(e, 0) > 0),
    }


def efficiency(
    readings: Sequence[tuple[Sequence[Line], Sequence[FileLines]]],
    nmin: int,
    *,
    orbitrap: bool = True,
) -> dict[str, tuple[float, int]]:
    """Element -> the run's line efficiency and the readings it rests on.

    Read with no efficiency: per committed reading, each single-element line
    testable in at least ``nmin`` files where no other reading holds it nor
    anything shadows it, free in :data:`EFF_SEEN` of them, gives the median
    of seen / predicted over those; an element's efficiency is the median
    over at least :data:`EFF_MIN_PAIRS` readings, clipped to :data:`EFF_CLIP`.

    :param readings: Each committed reading's lines and files.
    """
    per: dict[str, list[float]] = {}
    for lines, files in readings:
        for r in judge_lines(lines, files, {}, orbitrap=orbitrap):
            line = r.line
            if len(line.elements) != 1 or line.mode != FULL:
                continue
            tested = [
                p for p in r.per if p[3] and p[5].state not in (OCCUPIED, SHADOWED)
            ]
            if len(tested) < nmin:
                continue
            free = [p for p in tested if p[5].state == FREE and p[4] > 0]
            if not free or len(free) < EFF_SEEN * len(tested):
                continue
            per.setdefault(line.elements[0], []).append(
                statistics.median(p[5].height / p[4] for p in free)
            )
    return {
        element: (
            min(max(statistics.median(values), EFF_CLIP[0]), EFF_CLIP[1]),
            len(values),
        )
        for element, values in per.items()
        if len(values) >= EFF_MIN_PAIRS
    }


@dataclass(frozen=True)
class CarbonObserved:
    """The observed carbon count a reading is held to.

    :ivar count: The count; None where its source could not read one.
    :ivar se: Its standard error, None where unknown.
    :ivar n: The spectra or files it rests on.
    :ivar source: :data:`CARBON_RULE_C` or :data:`CARBON_PER_FILE`.
    :ivar why: Why it reads no count, where it does not.
    """

    count: float | None
    se: float | None
    n: int
    source: str
    why: str | None = None

    def to_json(self) -> dict:
        return {
            "count": _round(self.count, 3),
            "se": _round(self.se, 3),
            "n": self.n,
            "source": self.source,
            **({"why": self.why} if self.why else {}),
        }


@dataclass(frozen=True)
class CarbonFile:
    """One file's monoisotopic line and the peak at its 13C slot.

    :ivar height: The monoisotopic line's.
    :ivar slot: The slot's peak's, 0 where none stands there.
    :ivar snr: The monoisotopic line's S/N, None where unknown.
    :ivar gate: The file's height gate.
    :ivar occupied: Whether the slot's peak is another reading's line.
    """

    height: float
    slot: float
    snr: float | None
    gate: float
    occupied: bool = False

    def to_json(self) -> dict:
        return {
            "slot": round(self.slot, 3),
            **({"occupied": True} if self.occupied else {}),
        }


def per_file_carbon(
    files: Sequence[CarbonFile],
    ion_formula: str,
    mz: float,
    nmin: int,
    bias: float = 0.0,
) -> CarbonObserved:
    """The carbon count the files' own 13C lines read (the contract's
    fallback where rule C reads none): rule C's reading by height, over the
    files where the 13C line is predicted at :data:`C_KDL` times the gate and,
    where the file gives the line's S/N, at S/N
    :data:`~batch_vetoes.C_MIN_SNR13`, at least ``nmin`` of them, the slot
    another reading's in no more than ``C_OCC_MAX`` of them; divided by one
    plus the batch's bias where rule C read one."""
    n_carbon = ion_counts(ion_formula).get("C", 0)
    kept = [
        f
        for f in files
        if n_carbon > 0 and f.height * n_carbon * R13C >= C_KDL * f.gate
    ]
    reading = read_carbon_count(
        [
            CarbonSpectrum(
                height=f.height, line_height=f.slot, snr=f.snr, occupied=f.occupied
            )
            for f in kept
        ],
        ion_formula,
        mz,
        unknown_snr=True,
    )
    if reading is None:
        return CarbonObserved(None, None, 0, CARBON_PER_FILE, "no_carbon")
    if reading.n_used < nmin:
        return CarbonObserved(None, None, reading.n_used, CARBON_PER_FILE, "few_files")
    if (reading.occupied or 0.0) > C_OCC_MAX:
        return CarbonObserved(None, None, reading.n_used, CARBON_PER_FILE, "occupied")
    raw = reading.c_height_raw
    se = reading.se_height
    return CarbonObserved(
        None if raw is None else raw / (1.0 + bias),
        None if se is None or not math.isfinite(se) else se / (1.0 + bias),
        reading.n_used,
        CARBON_PER_FILE,
    )


def no_carbon(why: str) -> CarbonObserved:
    """The count of a reading the reference reads none of, with why
    (:data:`NO_CARBON_TOF`, :data:`NO_CARBON_ION_ONLY`,
    :data:`NO_CARBON_14N`): (c) tests nothing against it."""
    return CarbonObserved(None, None, 0, CARBON_PER_FILE, why)


def contradiction_c(
    observed: CarbonObserved | None, counts: Mapping[str, int]
) -> tuple[str | None, dict | None]:
    """(c): a candidate's carbons against the observed count.

    :return: ``contradicts`` or ``agrees`` with the reading, or None where it
        is not tested: no count, or a candidate whose +1 line 13C makes less
        than half of (a carbon-free one is tested).
    """
    if observed is None or observed.count is None:
        return None, None
    n_carbon = int(counts.get("C", 0))
    if n_carbon > 0 and c13_share(dict(counts)) < C_MIN_13C_SHARE:
        return None, None
    se = observed.se if observed.se is not None else 0.0
    tol = max(C_TOL_ABS, C_TOL_REL * n_carbon, C_TOL_SE * se)
    said = {
        "observed": round(observed.count, 3),
        "carbons": n_carbon,
        "tolerance": round(tol, 3),
        "source": observed.source,
    }
    if abs(observed.count - n_carbon) > tol:
        return "contradicts", said
    return "agrees", said


def twin_ratio(pairs: Sequence[tuple[float, float]], gate: float) -> float | None:
    """A file's 15N twin ratio: the :data:`TWIN_Q` quantile of 15N / 14N over
    the neutrals committed on both nitrate clusters whose 14N cluster is
    :data:`TWIN_BRIGHT_X` times the gate, at least :data:`TWIN_MIN_PAIRS` of
    them; None otherwise.

    :param pairs: Each such neutral's 14N and 15N cluster heights.
    """
    ratios = [
        h15 / h14 for h14, h15 in pairs if h14 >= TWIN_BRIGHT_X * gate and h14 > 0
    ]
    if len(ratios) < TWIN_MIN_PAIRS:
        return None
    return float(np.quantile(np.asarray(ratios, dtype=float), TWIN_Q))


@dataclass(frozen=True)
class TwinFile:
    """One file's 15N twin slot of a reading's peak.

    :ivar height: The reading's own line's.
    :ivar gate: The file's height gate.
    :ivar ratio: The file's twin ratio (:func:`twin_ratio`); None for none.
    :ivar seen: What the file holds at the twin's place.
    """

    height: float
    gate: float
    ratio: float | None
    seen: Seen | None


def contradiction_k(files: Sequence[TwinFile], nmin: int) -> dict | None:
    """(k): the 15N twin of a reading that can only be a 14N nitrate cluster,
    absent or too low (under half its prediction) in :data:`ABSENT_FRAC` of
    at least ``nmin`` testable files; None where it holds."""
    tested = bad = 0
    for f in files:
        if not f.ratio or f.seen is None:
            continue
        expected = f.height * f.ratio
        if expected < DET_X * f.gate or f.seen.state in (SHADOWED, OFFSCAN):
            continue
        tested += 1
        if not (
            f.seen.state in (FREE, OCCUPIED) and f.seen.height >= BAND[0] * expected
        ):
            bad += 1
    if tested >= nmin and tested and bad / tested >= ABSENT_FRAC:
        return {"bad": bad, "tested": tested}
    return None


@dataclass
class Candidate:
    """A reading test (b) reads: the committed one or a competitor.

    :ivar name: Its ion.
    :ivar lines: Every line it predicts, testable or not: what it predicts
        where another's line stands.
    :ivar records: Its testable lines judged over its files.
    :ivar refuted: Whether its own (a) or (c) refutes it: then it vouches for
        no line.
    :ivar committed: Whether it is the committed reading.
    :ivar labelled: Whether its ion carries the label (it makes the 14N line).
    """

    name: str
    lines: Sequence[Line]
    records: Sequence[LineRecord]
    refuted: bool = False
    committed: bool = False
    labelled: bool = False
    b: list[dict] = field(default_factory=list)


def _uninformative(f: FileLines, seen: Seen, ok: bool) -> bool:
    if f.height < f.gate:
        return True
    return ok and (seen.height < B_LINE_GATE_X * f.gate or seen.shoulder)


def _predicted_at(candidate: Candidate, offset: float, tol: float) -> float:
    return sum(
        line.ratio for line in candidate.lines if abs(line.offset - offset) <= tol
    )


def contradiction_b(
    candidates: Sequence[Candidate], eff: Mapping[str, float], nmin: int
) -> None:
    """(b), in place: each candidate's ``b``, the lines of others it predicts
    nothing comparable at (the module's docstring)."""
    for k in candidates:
        if k.refuted:
            continue
        for r in k.records:
            line = r.line
            if line.ratio < B_MIN_RATIO and line.mode != REAGENT_14N:
                continue
            considered = [
                p
                for p in r.per
                if (p[3] and p[5].state not in (SHADOWED, OFFSCAN)) or p[2]
            ]
            if line.mode != REAGENT_14N:
                considered = [
                    p for p in considered if not _uninformative(p[0], p[5], p[2])
                ]
            ok_files = [p for p in considered if p[2] and p[5].offset is not None]
            if len(ok_files) < nmin or len(ok_files) < ABSENT_FRAC * len(considered):
                continue
            factor = min((eff.get(e, 1.0) for e in line.elements), default=1.0)
            for j in candidates:
                if j is k or (line.mode == REAGENT_14N and j.labelled):
                    continue
                over = committed_over = 0
                predicted = []
                for f, _kind, _ok, _det, _exp, seen in ok_files:
                    tol = max(f.tol_mz, B_SAME_LINE_FWHM * (f.fwhm_mz or 0.0))
                    there = _predicted_at(j, seen.offset, tol)
                    predicted.append(there)
                    if seen.height > B_FACTOR * f.height * there * factor:
                        over += 1
                    elif k.committed and seen.height > (
                        B_FACTOR_COMMITTED * f.height * there * factor
                    ):
                        over += 1
                        committed_over += 1
                if over >= nmin and over / len(ok_files) >= ABSENT_FRAC:
                    j.b.append(
                        {
                            "line": line.label,
                            "of": k.name,
                            "seen": round(
                                statistics.median(
                                    p[5].height / p[0].height for p in ok_files
                                ),
                                4,
                            ),
                            "predicts": round(statistics.median(predicted), 6),
                            "over": over,
                            "files": len(ok_files),
                            **(
                                {"over_committed_band": committed_over}
                                if committed_over
                                else {}
                            ),
                        }
                    )


# --- A record ---------------------------------------------------------------------------


def line_entry(r: LineRecord) -> dict:
    """A judged line as a record keeps it: its counts over the files."""
    return {
        **r.line.to_json(),
        "tested": r.n_test,
        "bad": r.n_bad,
        "in_band": r.n_ok,
        "occupied": r.counts.get(OCC, 0),
        "tested_at_gate": r.n_test_x,
        "in_band_at_gate": r.n_ok_x,
    }


def file_entry(line: Line, f: FileLines, seen: Seen, eff: Mapping[str, float]) -> dict:
    """One file's reading of one line as a record keeps it: what the file
    held, the ratio seen / predicted (the prediction corrected by the run's
    efficiency), testable or why not (``under_snr`` where it is testable but
    under the S/N a contradiction asks), its outcome there, and in band under
    the contract's band and the run's efficiency."""
    expected = expected_height(line, f.height, eff)
    at_x, det = detectable(line, f, expected)
    kind, ok = outcome(line, seen, expected)
    entry = {**line.to_json(), **seen.to_json()}
    if expected > 0 and seen.state in (FREE, OCCUPIED):
        entry["seen_over_predicted"] = round(seen.height / expected, 4)
    if not line.testable:
        entry["testable"] = False
    elif seen.state in (SHADOWED, OFFSCAN):
        entry["testable"] = False
        entry["why"] = seen.state
    elif not at_x:
        entry["testable"] = False
        entry["why"] = NOT_DETECTABLE
    else:
        entry["testable"] = True
        if not det:
            entry["why"] = NOT_SNR
    if kind is not None:
        entry["outcome"] = kind
    entry["in_band"] = ok
    return entry


def thresholds() -> dict:
    """The constants, as a record names them."""
    return {
        "nmin_files": NMIN_FILES,
        "nmin_one_file": NMIN_ONE_FILE,
        "det_x": DET_X,
        "det_x_minor": DET_X_MINOR,
        "det_snr": DET_SNR,
        "band": list(BAND),
        "scan_margin_da": SCAN_MARGIN_DA,
        "absent_frac": ABSENT_FRAC,
        "match_frac": MATCH_FRAC,
        "b_factor": B_FACTOR,
        "b_factor_committed": B_FACTOR_COMMITTED,
        "b_min_ratio": B_MIN_RATIO,
        "c_tol": [C_TOL_ABS, C_TOL_REL, C_TOL_SE],
        "c_min_snr13": C_MIN_SNR13,
        "d15n_twin": D15N_TWIN,
        "efficiency_clip": list(EFF_CLIP),
        "edge_percentile": EDGE_PERCENTILE,
    }
