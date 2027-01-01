"""A reading's isotope lines over its files, and peaky's tests a, b, c and k.

The reference engine reads a reading's isotope lines, and each competitor's,
in every file the reading was seen in, and refutes or excludes a reading on
them (its contract at ``v0.11.0b1``, section 5.3). The model and the tests are
``mascope_tools.composition.line_tests``'s; this module reads what a sample's
spectrum holds at each line, and records it with no verdict on a tier or a
level (``docs/dev/assignment_levels.md``, "The fact map", step 1). The
identification level reads it (``level_inputs``). The per-sample line record
the absent-line rule reads (``peak_facts.PREDICTED_ENVELOPE``) stays as it is.

Per sample, after the competitors are recorded (:func:`record_isotope_lines`):

- **each committed monoisotopic row's lines** (:data:`ISOTOPE_LINES` in its
  facts): its file's height gate, its own line's height and S/N, and per
  predicted line testable in that file at the gate or found there: what the
  file holds (``line_tests.Seen``), the ratio seen / predicted, testable or
  why not, and in band under the contract's band and the run's efficiency;
  the peak at its 13C slot, or why the contract reads no carbon count of it
  (``c13_exempt``: on a TOF, an ion-only pair, a 14N nitrate cluster on a
  labelled run); on a labelled-nitrate run, its 15N twin's place;
  and the same reading of each competitor's lines (its record's
  ``competitors`` and ``not_counted``, the shadow's included), what a batch
  pools;
- **the one-file source's tests** on each row (``source``): (a), (b), (c) and
  (k) over its one file, the matched elements split into the neutral's and
  the adduct's, and each competitor's outcome;
- **the 13C gate** on each row (``c13_gate``), on an Orbitrap: whether its
  13C line, predicted at S/N 10, lies in the run's own 13C band, the carbon
  fact of the per-sample level and of a one-file source
  (``mascope_tools.composition.series_lines.c13_gate``); nothing refutes a
  reading while the file is read, so every committed row is a point of the
  band;
- **the run's line efficiency** per element, its height gate and its own 13C
  band, in the run's level space record (:data:`RUN_RECORD`).

Per batch peak (:func:`batch_line_tests`), the batch's level stage pools its
members' records, one member per sample, its brightest: the batch's
efficiency per ionization mode, and (a), (b), (c) and (k) over the samples
with the testable ones counted, (b) against the competitors of its window
record and (c) against rule C's carbon count where "Read batch checks" read
one (``batch_vetoes``), else the members' own 13C lines, and none where the
members' runs read none.

Where Mascope reads differently: the position window is the run's match
window about the line where the row's own peak places it, as the contract
places it, but not the contract's height-dependent window; a merged line is
probed at its centroid; the contract's reach to a line displaced toward a
taller neighbour and its ringing zone are not read; no reading is refuted
while the files are read, so a refuted reading's own line is still another's
occupant; (b) does not set aside an in-band line whose place, pooled over the
files, lies nearer another committed reading's own line than the prediction
(the contract's ``_line_is_neighbour``): in one file such a peak mostly reads
occupied, but over a batch a peak that is another reading's own line in some
samples and no reading's in others counts as in band; and (k) is asked of a
competitor every one of whose readings is a 14N nitrate cluster, not of its
decompositions. A batch competitor is tested on its own lines in the samples
whose row listed it, the only spectra its lines were read in.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    CALIBRATED_WINDOW_KEY,
    batch_checks_record_reads,
)
from mascope_backend.api.new.peak_assignments.batch_vetoes import (
    CARBON_COUNT,
    standing_vetoes,
)
from mascope_backend.api.new.peak_assignments.level_competitors import (
    BATCH_COMPETITORS,
)
from mascope_backend.api.new.peak_assignments.line_facts import predicted_envelope
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    COMPETITORS,
    PEAK_FACTS,
    provenance_of,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ARTIFACT,
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_REAGENT,
)
from mascope_tools.composition.batch_vetoes import C_NMIN as RULE_C_NMIN
from mascope_tools.composition.batch_vetoes import (
    C_OCC_MAX,
    D13C,
    ion_counts,
)
from mascope_tools.composition.decompositions import is_ion_only, profile_channels
from mascope_tools.composition.diagnostic_isotopologues import ion_charge
from mascope_tools.composition.line_tests import (
    ABSENT,
    B_LINE_GATE_X,
    B_SHOULDER_FWHM,
    B_SHOULDER_X,
    BAND,
    C_SLOT_PPM,
    CARBON_RULE_C,
    CL37_NEIGHBOUR_FWHM,
    D15N_TWIN,
    FREE,
    MIN_LINE_RATIO,
    NITRATE_14N,
    NITRATE_15N,
    NMIN_FILES,
    NMIN_ONE_FILE,
    NO_CARBON_14N,
    NO_CARBON_ION_ONLY,
    NO_CARBON_TOF,
    OCCUPIED,
    OFFSCAN,
    REAGENT_14N,
    SCAN_MARGIN_DA,
    SHADOW_FRAC,
    SHADOW_FWHM,
    SHADOWED,
    Candidate,
    CarbonFile,
    CarbonObserved,
    FileLines,
    Line,
    Seen,
    TwinFile,
    contradiction_a,
    contradiction_b,
    contradiction_c,
    contradiction_k,
    efficiency,
    expected_height,
    file_entry,
    height_gate,
    judge_lines,
    line_entry,
    lines_of,
    matched,
    no_carbon,
    pack,
    per_file_carbon,
    split_elements,
    thresholds,
    twin_ratio,
    unpack,
)
from mascope_tools.composition.series_lines import c13_gate


#: The fact's key in a committed row's facts record.
ISOTOPE_LINES = "isotope_lines"

#: The key of the run's record in its level space record
#: (``row_terms.LEVEL_SPACE_KEY``), and of a batch peak's in its pair facts.
RUN_RECORD = "isotope_lines"

#: The competitors' lists a row's record reads, and those it skips: the
#: context's windows keep their readings out, and they are never tested.
TESTED_LISTS = ("competitors", "not_counted")

#: A line is read in a file where its predicted height reaches this share of
#: the file's height gate: the bar test (b) reads an in-band line at
#: (``line_tests.B_LINE_GATE_X``) over the band's top (``line_tests.BAND``).
#: A fainter line is not testable, at ``line_tests.DET_X`` times the gate at
#: the least, and seen in band it stays under the gate, where (b) sets it
#: aside. The labelled reagent's 14N line is read at any height: (b) reads it
#: so.
READ_OF_GATE = B_LINE_GATE_X / BAND[1]


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


# --- What a peak is ------------------------------------------------------------------


@dataclass(frozen=True)
class Role:
    """Whose a peak is: ``M0`` (a committed reading's own line), ``reagent``,
    ``iso`` (a committed reading's isotope line, ``owner`` its row), or
    ``artifact``."""

    kind: str
    owner: str | None = None
    row: str | None = None


def peak_roles(
    rows: Iterable[dict], artifact_peak_ids: Iterable[str] = ()
) -> dict[str, Role]:
    """Each peak a row of the run holds, by its id, with the role that
    counts: an artifact first, then a reading's own line, a reagent's, an
    isotope line."""
    rank = {ROLE_ARTIFACT: 0, ROLE_M0: 1, ROLE_REAGENT: 2, "iso": 3}
    roles: dict[str, Role] = {}

    def put(peak: str, role: Role) -> None:
        held = roles.get(peak)
        if held is None or rank[role.kind] < rank[held.kind]:
            roles[peak] = role

    for peak in artifact_peak_ids:
        put(str(peak), Role(ROLE_ARTIFACT))
    for row in rows:
        peak = row.get("sample_peak_id")
        if peak is None:
            continue
        role = row.get("role")
        if role == ROLE_ARTIFACT:
            put(str(peak), Role(ROLE_ARTIFACT))
        elif role == ROLE_M0 and row.get("assigned_formula"):
            put(str(peak), Role(ROLE_M0, row=str(row.get("peak_assignment_id"))))
        elif role == ROLE_REAGENT:
            put(str(peak), Role(ROLE_REAGENT))
        elif role == ROLE_ISO_CHILD and row.get("owner_peak_assignment_id"):
            put(str(peak), Role("iso", owner=str(row["owner_peak_assignment_id"])))
    return roles


# --- One file's reading of a line ------------------------------------------------------


@dataclass(frozen=True)
class Anchor:
    """A committed row's own peak in its sample, and how its lines are read.

    :ivar row: The row's id.
    :ivar peak: Its peak's id.
    :ivar mz: The peak's m/z.
    :ivar height: Its height.
    :ivar snr: Its S/N, None where the file gives none.
    :ivar tol_ppm: The run's match window.
    :ivar fwhm_mz: The peak width at it; None where the run read none.
    """

    row: str
    peak: str
    mz: float
    height: float
    snr: float | None
    tol_ppm: float
    fwhm_mz: float | None

    def tol_mz(self, mz: float) -> float:
        return mz * self.tol_ppm * 1e-6

    def file(self, sample: str, gate: float, seen: Mapping[str, Seen]) -> FileLines:
        return FileLines(
            sample,
            self.height,
            self.snr,
            gate,
            self.fwhm_mz,
            self.tol_mz(self.mz),
            seen,
        )


def probe(
    spectrum: SpectrumLines,
    roles: Mapping[str, Role],
    anchor: Anchor,
    line_mz: float,
    expected: float,
    *,
    shadow_fwhm: float = SHADOW_FWHM,
) -> Seen:
    """What the spectrum holds at one line (``line_tests.Seen``).

    The window is the run's match window about ``line_mz``, the line where
    the row's own peak places it: that peak's m/z and the line's offset from
    it, as the contract places a line. The row's own mass error is in that
    m/z already, so the line is not moved by it again. Off the scan within
    ``line_tests.SCAN_MARGIN_DA`` of its edge (``SpectrumLines.span``); only
    artifacts in the window, or nothing but a peak at half the line's
    predicted height within ``shadow_fwhm`` widths, shadow it; else the
    tallest peak no artifact holds is the line, free unless another reading
    holds it as its own line, a reagent's, or another reading's isotope line.
    """
    tol = anchor.tol_mz(line_mz)
    span = spectrum.span()
    if span is None or not (
        span[0] + SCAN_MARGIN_DA <= line_mz - tol
        and line_mz + tol <= span[1] - SCAN_MARGIN_DA
    ):
        return Seen(OFFSCAN)
    width = anchor.fwhm_mz or 0.0
    reach = max(tol, shadow_fwhm * width, B_SHOULDER_FWHM * width)
    near = [
        (peak, mz, height, abs(mz - line_mz))
        for peak, mz, height in spectrum.around(line_mz, reach)
        if peak != anchor.peak
    ]
    inside = [entry for entry in near if entry[3] <= tol]
    held = [entry for entry in inside if _kind(roles, entry[0]) != ROLE_ARTIFACT]
    if inside and not held:
        return Seen(SHADOWED)
    if not held:
        shadowing = [
            entry
            for entry in near
            if entry[3] <= shadow_fwhm * width and entry[2] >= SHADOW_FRAC * expected
        ]
        return Seen(SHADOWED if shadowing and width > 0 else ABSENT)
    peak, mz, height, _ = max(held, key=lambda entry: entry[2])
    role = roles.get(peak)
    own_line = role is not None and role.kind == "iso" and role.owner == anchor.row
    occupied = role is not None and (
        role.kind in (ROLE_M0, ROLE_REAGENT) or (role.kind == "iso" and not own_line)
    )
    shoulder = width > 0 and any(
        abs(other_mz - mz) <= B_SHOULDER_FWHM * width
        and other_height > B_SHOULDER_X * height
        for other, other_mz, other_height, _ in near
        if other != peak
    )
    return Seen(
        OCCUPIED if occupied else FREE,
        height,
        mz - anchor.mz,
        own_line,
        shoulder,
    )


def _kind(roles: Mapping[str, Role], peak: str) -> str | None:
    role = roles.get(peak)
    return None if role is None else role.kind


def candidate_lines(
    ion_formula: str | None,
    resolution,
    *,
    tof: bool,
) -> list[Line]:
    """A reading's lines as the file resolves them (``line_tests.lines_of``),
    predicted to the contract's own depth (``line_tests.MIN_LINE_RATIO``):
    test (b) sums what a reading predicts wherever another's line stands, so
    a shallower floor would read a line it cuts as nothing there."""
    ion = str(ion_formula or "").strip()
    charge = ion_charge(ion)
    if charge is None:
        return []
    envelope = predicted_envelope(ion, MIN_LINE_RATIO, resolution)
    if envelope is None:
        return []
    mzs, shares, labels = envelope
    # Each line is named by its main member, which no other line holds: a
    # reading's lines are keyed by their names.
    return lines_of(mzs, shares, labels, ion_counts(ion), charge=charge, tof=tof)


class LineCache:
    """Each ion's lines (:func:`candidate_lines`) once per resolving power: a
    competitor recurs over a sample's rows and a batch's peaks."""

    def __init__(self, resolution) -> None:
        self.resolution = resolution
        self._held: dict[tuple[str, bool], list[Line]] = {}

    def __call__(self, ion: str, *, tof: bool) -> list[Line]:
        key = (ion, tof)
        held = self._held.get(key)
        if held is None:
            held = self._held[key] = candidate_lines(ion, self.resolution, tof=tof)
        return held


def labelled_nitrate(profile: Any) -> bool:
    """Whether a run's reagent profile clusters on the labelled nitrate."""
    return NITRATE_15N in profile_channels(profile)


def carbon_exempt(channel: str | None, *, tof: bool, labelled: bool) -> str | None:
    """Why the contract reads no carbon count of a reading through
    ``channel``, so (c) tests nothing at its peak (``line_tests.no_carbon``);
    None where it reads one: on a TOF, of an ion-only channel
    (``decompositions.is_ion_only``), or of the 14N nitrate cluster on a run
    that also clusters on the labelled nitrate."""
    if tof:
        return NO_CARBON_TOF
    if is_ion_only(channel):
        return NO_CARBON_ION_ONLY
    if labelled and channel == NITRATE_14N:
        return NO_CARBON_14N
    return None


def read_lines(
    spectrum: SpectrumLines,
    roles: Mapping[str, Role],
    anchor: Anchor,
    lines: Sequence[Line],
    gate: float,
) -> dict[str, Seen]:
    """What the file holds at each testable line a file could say anything
    of: one at its gate, or one found there, of the lines predicted at
    :data:`READ_OF_GATE` of the gate."""
    seen: dict[str, Seen] = {}
    for line in lines:
        if not line.testable:
            continue
        expected = expected_height(line, anchor.height, {})
        if expected < READ_OF_GATE * gate and line.mode != REAGENT_14N:
            continue
        found = probe(
            spectrum,
            roles,
            anchor,
            anchor.mz + line.offset,
            expected,
            shadow_fwhm=CL37_NEIGHBOUR_FWHM if "37Cl" in line.isotopes else SHADOW_FWHM,
        )
        if expected >= line.det_x * gate or found.state in (FREE, OCCUPIED):
            seen[line.label] = found
    return seen


def _carbon_slot(
    spectrum: SpectrumLines,
    roles: Mapping[str, Role],
    anchor: Anchor,
    charge: int,
    gate: float,
) -> CarbonFile | None:
    """The peak at the reading's 13C slot, the nearest within
    ``line_tests.C_SLOT_PPM`` no artifact holds; 0 where none stands there;
    None where the slot is off the scan, as its 13C line is
    (``line_tests.SCAN_MARGIN_DA``), or only an artifact stands there: an
    artifact is never the line."""
    target = anchor.mz + D13C / (abs(charge) or 1)
    reach = target * C_SLOT_PPM * 1e-6
    span = spectrum.span()
    if span is None or not (
        span[0] + SCAN_MARGIN_DA <= target <= span[1] - SCAN_MARGIN_DA
    ):
        return None
    there = [
        entry for entry in spectrum.around(target, reach) if entry[0] != anchor.peak
    ]
    near = [entry for entry in there if _kind(roles, entry[0]) != ROLE_ARTIFACT]
    if there and not near:
        return None
    if not near:
        return CarbonFile(anchor.height, 0.0, anchor.snr, gate)
    peak, _mz, height = min(near, key=lambda entry: abs(entry[1] - target))
    role = roles.get(peak)
    occupied = role is not None and (
        role.kind == ROLE_M0 or (role.kind == "iso" and role.owner != anchor.row)
    )
    return CarbonFile(anchor.height, height, anchor.snr, gate, occupied)


# --- A sample --------------------------------------------------------------------------


def _competitor_ions(row: dict) -> list[dict]:
    """The row's competitors whose ion a line can be predicted of, from its
    competitors record's lists (:data:`TESTED_LISTS`)."""
    record = (provenance_of(row).get(PEAK_FACTS) or {}).get(COMPETITORS)
    if not isinstance(record, dict):
        return []
    out = []
    for name in TESTED_LISTS:
        for entry in record.get(name) or []:
            ion = str(entry.get("ion") or "")
            if ion_charge(ion) is None or " line of " in ion:
                continue
            out.append(
                {
                    "ion": ion,
                    "list": name,
                    "channels": sorted(
                        {
                            str(reading.get("mechanism") or "")
                            for reading in entry.get("readings") or []
                        }
                    ),
                }
            )
    return out


def nitrate_only(channels: Sequence[str]) -> bool:
    """Whether every reading of a competitor is a 14N nitrate cluster, so its
    15N twin can test it (k)."""
    return bool(channels) and all(channel == NITRATE_14N for channel in channels)


def sample_twin_ratio(
    rows: Iterable[dict], notation_by_id: Mapping[str, str], gate: float
) -> float | None:
    """The sample's 15N twin ratio (``line_tests.twin_ratio``) over the
    neutrals it commits on both nitrate clusters, the tallest of each."""
    tallest: dict[tuple[str, str], float] = {}
    for row in rows:
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            continue
        channel = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if channel not in (NITRATE_14N, NITRATE_15N):
            continue
        height = _number(row.get("sample_peak_intensity")) or 0.0
        key = (str(row["assigned_formula"]), channel)
        tallest[key] = max(tallest.get(key, 0.0), height)
    pairs = [
        (h14, tallest[(neutral, NITRATE_15N)])
        for (neutral, channel), h14 in tallest.items()
        if channel == NITRATE_14N and (neutral, NITRATE_15N) in tallest
    ]
    return twin_ratio(pairs, gate)


@dataclass
class _Row:
    """One committed row being read."""

    row: dict
    anchor: Anchor
    lines: list[Line]
    seen: dict[str, Seen]
    carbon: CarbonFile | None
    carbon_exempt: str | None
    twin: Seen | None
    twin_ratio: float | None
    competitors: list[tuple[dict, list[Line], dict[str, Seen]]]


def _anchor(row: dict, spectrum: SpectrumLines, tol_ppm: float) -> Anchor | None:
    peak = str(row.get("sample_peak_id"))
    found = spectrum.peak(peak)
    if found is None or found[1] <= 0:
        return None
    mz, height = found
    fwhm_ppm = spectrum.fwhm_ppm(mz)
    return Anchor(
        str(row.get("peak_assignment_id") or ""),
        peak,
        mz,
        height,
        spectrum.of(peak).snr,
        tol_ppm,
        None if fwhm_ppm is None else mz * fwhm_ppm * 1e-6,
    )


def _read_row(
    row: dict,
    spectrum: SpectrumLines,
    roles: Mapping[str, Role],
    *,
    gate: float,
    tol_ppm: float,
    lines_of_ion: LineCache,
    tof: bool,
    twin_q: float | None,
    channels: Mapping[str, str],
    labelled: bool,
) -> _Row | None:
    anchor = _anchor(row, spectrum, tol_ppm)
    if anchor is None:
        return None
    ion = str(row.get("ion_formula") or "")
    lines = lines_of_ion(ion, tof=tof)
    seen = read_lines(spectrum, roles, anchor, lines, gate)
    exempt = carbon_exempt(
        channels.get(str(row.get("ionization_mechanism_id"))),
        tof=tof,
        labelled=labelled,
    )
    carbon = (
        None
        if exempt
        else _carbon_slot(spectrum, roles, anchor, ion_charge(ion) or 1, gate)
    )
    twin = None
    if twin_q is not None:
        twin = probe(
            spectrum, roles, anchor, anchor.mz + D15N_TWIN, anchor.height * twin_q
        )
    competitors = []
    for entry in _competitor_ions(row):
        found = lines_of_ion(entry["ion"], tof=tof)
        competitors.append(
            (entry, found, read_lines(spectrum, roles, anchor, found, gate))
        )
    return _Row(row, anchor, lines, seen, carbon, exempt, twin, twin_q, competitors)


def _source_tests(
    read: _Row,
    files: FileLines,
    eff: Mapping[str, float],
    *,
    orbitrap: bool,
    twin_q: float | None,
    gate: float,
) -> dict:
    """The one-file source's tests of a row and of its competitors."""
    nmin = NMIN_ONE_FILE
    row = read.row
    observed = (
        no_carbon(read.carbon_exempt)
        if read.carbon_exempt
        else per_file_carbon(
            [read.carbon] if read.carbon is not None else [],
            str(row.get("ion_formula") or ""),
            read.anchor.mz,
            nmin,
        )
    )
    twin_files = [TwinFile(read.anchor.height, gate, twin_q, read.twin)]
    return pooled_tests(
        committed=(read.lines, [files], read.lines),
        neutral=str(row.get("assigned_formula") or ""),
        ion=str(row.get("ion_formula") or ""),
        competitors=[
            (entry, lines, [read.anchor.file(files.sample, gate, seen)], lines)
            for entry, lines, seen in read.competitors
        ],
        eff=eff,
        nmin=nmin,
        observed=observed,
        twins=twin_files,
        orbitrap=orbitrap,
        per_line=False,
    )


def pooled_tests(
    *,
    committed: tuple[Sequence[Line], Sequence[FileLines], Sequence[Line]],
    neutral: str,
    ion: str,
    competitors: Sequence[
        tuple[dict, Sequence[Line], Sequence[FileLines], Sequence[Line]]
    ],
    eff: Mapping[str, float],
    nmin: int,
    observed: CarbonObserved | None,
    twins: Sequence[TwinFile],
    orbitrap: bool,
    per_line: bool = True,
) -> dict:
    """The tests over a reading's files: (a), (b), (c) of the committed
    reading, the matched elements split, and the competitors its or their own
    (a), (b), (c) or (k) exclude, each with what excluded it; the others stand.

    :param committed: The committed reading's lines judged, its files, and
        every line it predicts, which test (b) reads where another's line
        stands.
    :param neutral: Its neutral.
    :param ion: Its ion.
    :param competitors: Each competitor's entry (``ion``, ``list``,
        ``channels``), its lines judged, its files and every line it predicts.
    :param eff: The run's line efficiency per element.
    :param nmin: The testable files a test needs.
    :param observed: The observed carbon count.
    :param twins: Each file's 15N twin slot.
    :param per_line: Whether to keep each line's counts over the files: a
        row's one file keeps its lines' readings beside the tests instead.
    """
    lines, files, predicted = committed
    records = judge_lines(lines, files, eff, orbitrap=orbitrap)
    a = contradiction_a(records, nmin)
    c_verdict, c_said = contradiction_c(observed, ion_counts(ion))
    elements, labels = matched(records, nmin)
    own = Candidate(
        ion,
        predicted,
        records,
        refuted=bool(a) or c_verdict == "contradicts",
        committed=True,
        labelled="^" in ion,
    )
    others = []
    for entry, competitor_lines, competitor_files, every in competitors:
        competitor_records = judge_lines(
            competitor_lines, competitor_files, eff, orbitrap=orbitrap
        )
        others.append(
            (
                entry,
                Candidate(
                    entry["ion"],
                    every,
                    competitor_records,
                    labelled="^" in entry["ion"],
                ),
                contradiction_a(competitor_records, nmin),
                contradiction_c(observed, ion_counts(entry["ion"])),
            )
        )
    for _entry, candidate, ca, (cv, _) in others:
        candidate.refuted = bool(ca) or cv == "contradicts"
    contradiction_b([own, *(item[1] for item in others)], eff, nmin)
    outcomes = [
        _competitor_outcome(entry, candidate, ca, c, twins, nmin)
        for entry, candidate, ca, c in others
    ]
    record: dict[str, Any] = {
        "nmin": nmin,
        "files": len({f.sample for f in files}),
        "a": a,
        "b": own.b,
        "matched": {
            **split_elements(elements, ion_counts(neutral)),
            "lines": labels,
        },
        "competitors_tested": len(outcomes),
        "excluded": [outcome for outcome in outcomes if outcome is not None],
    }
    if per_line:
        record["lines"] = [line_entry(r) for r in records if r.n_test_x or r.n_det]
    if observed is not None:
        record["carbon"] = observed.to_json()
    if c_said is not None:
        record["c"] = {"verdict": c_verdict, **c_said}
    record["contradicted"] = bool(a or own.b or c_verdict == "contradicts")
    return record


def _competitor_outcome(
    entry: dict,
    candidate: Candidate,
    a: list[dict],
    c: tuple[str | None, dict | None],
    twins: Sequence[TwinFile],
    nmin: int,
) -> dict | None:
    """What excludes a competitor, with the files its lines were tested in;
    None where nothing does. (k) is asked only where every reading of it is
    a 14N nitrate cluster."""
    k = (
        contradiction_k(twins, nmin)
        if nitrate_only(entry.get("channels") or [])
        else None
    )
    found: dict[str, Any] = {
        "ion": entry["ion"],
        "list": entry.get("list"),
        "files": len({f.sample for f in _files_read(candidate)}),
    }
    if a:
        found["a"] = a
    if candidate.b:
        found["b"] = candidate.b
    if c[0] == "contradicts":
        found["c"] = {"verdict": c[0], **(c[1] or {})}
    if k is not None:
        found["k"] = k
    return found if len(found) > 3 else None


def _files_read(candidate: Candidate) -> list[FileLines]:
    """The files a candidate's lines were tested in."""
    return [p[0] for r in candidate.records for p in r.per]


def _row_record(
    read: _Row, sample: str, gate: float, eff: Mapping[str, float], tof: bool
) -> dict:
    """The per-sample record of a committed row's lines."""
    files = read.anchor.file(sample, gate, read.seen)
    by_label = {line.label: line for line in read.lines}
    return {
        "file": {
            "gate": round(gate, 3),
            "height": round(read.anchor.height, 3),
            "snr": None if read.anchor.snr is None else round(read.anchor.snr, 2),
            "fwhm_mz": None
            if read.anchor.fwhm_mz is None
            else round(read.anchor.fwhm_mz, 6),
            "tol_mz": round(files.tol_mz, 6),
            **({"tof": True} if tof else {}),
        },
        "lines": [
            file_entry(by_label[label], files, seen, eff)
            for label, seen in read.seen.items()
        ],
        **({"c13_slot": read.carbon.to_json()} if read.carbon is not None else {}),
        **({"c13_exempt": read.carbon_exempt} if read.carbon_exempt else {}),
        **(
            {"twin": read.twin.to_json(), "twin_ratio": round(read.twin_ratio, 5)}
            if read.twin is not None and read.twin_ratio is not None
            else {}
        ),
        "competitors": [
            {
                "ion": entry["ion"],
                "list": entry["list"],
                "channels": entry["channels"],
                "lines": [
                    pack(line, seen[line.label]) for line in lines if line.label in seen
                ],
            }
            for entry, lines, seen in read.competitors
        ],
    }


def _read_rows(
    rows: Sequence[dict],
    spectrum: SpectrumLines,
    roles: Mapping[str, Role],
    **how: Any,
) -> list[_Row]:
    """Every committed monoisotopic row that carries its facts record, read
    (:func:`_read_row`)."""
    reads = []
    for row in rows:
        if (
            row.get("role") != ROLE_M0
            or not row.get("assigned_formula")
            or not isinstance(provenance_of(row).get(PEAK_FACTS), dict)
        ):
            continue
        read = _read_row(row, spectrum, roles, **how)
        if read is not None:
            reads.append(read)
    return reads


def _c13_gates(
    reads: Sequence[_Row],
    sample: str,
    gate: float,
    eff: Mapping[str, float],
    tof: bool,
) -> tuple[Any, list[dict | None]]:
    """The run's own 13C band and each row's 13C gate, the per-sample
    level's and a one-file source's carbon fact (``series_lines.c13_gate``);
    none on a TOF, whose 13C line gives none."""
    if tof:
        return None, [None] * len(reads)
    return c13_gate(
        [(read.lines, [read.anchor.file(sample, gate, read.seen)]) for read in reads],
        eff,
        NMIN_ONE_FILE,
    )


def record_isotope_lines(
    rows: Iterable[dict],
    *,
    spectrum: SpectrumLines | None,
    heights: Sequence[float],
    mz_tolerance_ppm: float | None,
    notation_by_id: Mapping[str, str],
    resolution=None,
    artifact_peak_ids: Iterable[str] = (),
    instrument_type: str | None = None,
    sample: str = "",
    labelled: bool = False,
) -> dict:
    """Record each committed row's lines and its one-file source's tests (the
    module's docstring); the run's record.

    Recorded on a row that carries its facts record only, as the competitors
    are.

    :param rows: The run's rows, mutated in place.
    :param spectrum: The sample's peaks; None where the run read none.
    :param heights: Its peaks' heights, which set its height gate.
    :param mz_tolerance_ppm: The run's match window, which a line is read in.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param resolution: The file's resolving power as a function of m/z.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param instrument_type: The sample's instrument class.
    :param sample: The sample's id, as a file's name in the record.
    :param labelled: Whether the run reads the labelled nitrate.
    :return: The run's record: the gate, the efficiency per element, the
        twin ratio, the 13C band, and what its rows came to; or why nothing
        was read.
    """
    started = time.monotonic()
    gate = height_gate(heights)
    tolerance = _number(mz_tolerance_ppm)
    if spectrum is None or tolerance is None or tolerance <= 0 or gate is None:
        return {
            "read": False,
            "why": "no_spectrum"
            if spectrum is None
            else "no_match_window"
            if tolerance is None or tolerance <= 0
            else "no_heights",
        }
    rows = list(rows)
    tof = (instrument_type or "").strip().lower() == "tof"
    twin_q = sample_twin_ratio(rows, notation_by_id, gate) if labelled else None
    reads = _read_rows(
        rows,
        spectrum,
        peak_roles(rows, artifact_peak_ids),
        gate=gate,
        tol_ppm=tolerance,
        lines_of_ion=LineCache(resolution),
        tof=tof,
        twin_q=twin_q,
        channels=notation_by_id,
        labelled=labelled,
    )
    eff_found = efficiency(
        [(read.lines, [read.anchor.file(sample, gate, read.seen)]) for read in reads],
        NMIN_ONE_FILE,
        orbitrap=not tof,
    )
    eff = {element: value for element, (value, _n) in eff_found.items()}
    c13_band, c13_gates = _c13_gates(reads, sample, gate, eff, tof)
    contradicted = excluded = 0
    for read, c13 in zip(reads, c13_gates):
        fact = _row_record(read, sample, gate, eff, tof)
        if c13 is not None:
            fact["c13_gate"] = c13
        fact["source"] = _source_tests(
            read,
            read.anchor.file(sample, gate, read.seen),
            eff,
            orbitrap=not tof,
            twin_q=twin_q,
            gate=gate,
        )
        provenance_of(read.row)[PEAK_FACTS][ISOTOPE_LINES] = fact
        contradicted += fact["source"]["contradicted"]
        excluded += len(fact["source"]["excluded"])
    return {
        "read": True,
        "gate": round(gate, 3),
        "efficiency": {
            element: {"efficiency": round(value, 4), "readings": n}
            for element, (value, n) in sorted(eff_found.items())
        },
        "twin_ratio": None if twin_q is None else round(twin_q, 4),
        "c13_band": None if c13_band is None else c13_band.to_json(),
        "rows": len(reads),
        "contradicted": contradicted,
        "competitors_excluded": excluded,
        "thresholds": thresholds(),
        "seconds": round(time.monotonic() - started, 2),
    }


def describe(record: dict) -> str:
    """One line of a sample's record, for the run's log."""
    if not record.get("read"):
        return f"isotope line tests: not read ({record.get('why')})"
    eff = ", ".join(
        f"{element} {entry['efficiency']:.2f}"
        for element, entry in (record.get("efficiency") or {}).items()
    )
    return (
        f"isotope line tests: {record['rows']} rows, {record['contradicted']} "
        f"contradicted by their own lines, {record['competitors_excluded']} "
        f"competitors excluded; efficiency {eff or 'not measured'} "
        f"({record['seconds']} s)"
    )


# --- A batch ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Member:
    """One member of a batch peak, as the line tests pool it.

    :ivar sample: Its sample.
    :ivar intensity: Its height: of a sample's members, the brightest stands.
    :ivar fact: Its row's :data:`ISOTOPE_LINES` record; None where its run
        recorded none.
    """

    sample: str
    intensity: float | None
    fact: Mapping | None


def _member_file(sample: str, record: Mapping) -> FileLines | None:
    block = record.get("file") or {}
    height, gate = _number(block.get("height")), _number(block.get("gate"))
    if height is None or gate is None:
        return None
    return FileLines(
        sample,
        height,
        _number(block.get("snr")),
        gate,
        _number(block.get("fwhm_mz")),
        _number(block.get("tol_mz")) or 0.0,
        {},
    )


def _packed_lines(entries: Iterable) -> tuple[dict[str, Line], dict[str, Seen]]:
    lines: dict[str, Line] = {}
    seen: dict[str, Seen] = {}
    for entry in entries:
        found = unpack(entry)
        if found is None:
            continue
        lines.setdefault(found[0].label, found[0])
        seen[found[0].label] = found[1]
    return lines, seen


def _kept_lines(entries: Iterable[Mapping]) -> tuple[dict[str, Line], dict[str, Seen]]:
    lines: dict[str, Line] = {}
    seen: dict[str, Seen] = {}
    for entry in entries:
        line = Line.from_json(entry)
        if line is None:
            continue
        lines.setdefault(line.label, line)
        seen[line.label] = Seen.from_json(entry)
    return lines, seen


@dataclass
class _Pooled:
    """A batch peak's members' records, read back."""

    lines: dict[str, Line]
    files: list[FileLines]
    carbon: list[CarbonFile]
    twins: list[TwinFile]
    competitors: dict[str, tuple[dict, dict[str, Line], list[FileLines]]]
    tof: bool = False
    #: Why its members' runs read no carbon count (:func:`carbon_exempt`).
    c13_exempt: str | None = None


def pool_members(members: Sequence[Member]) -> _Pooled | None:
    """A batch peak's members' line records, one per sample, its brightest;
    None where none recorded any."""
    best: dict[str, Member] = {}
    for member in members:
        if not isinstance(member.fact, Mapping):
            continue
        held = best.get(member.sample)
        if held is None or (member.intensity or 0.0) > (held.intensity or 0.0):
            best[member.sample] = member
    if not best:
        return None
    pooled = _Pooled({}, [], [], [], {})
    for sample in sorted(best):
        record = best[sample].fact
        base = _member_file(sample, record)
        if base is None:
            continue
        pooled.tof = pooled.tof or bool((record.get("file") or {}).get("tof"))
        exempt = record.get("c13_exempt")
        if pooled.c13_exempt is None and isinstance(exempt, str):
            pooled.c13_exempt = exempt
        lines, seen = _kept_lines(record.get("lines") or [])
        for label, line in lines.items():
            pooled.lines.setdefault(label, line)
        pooled.files.append(_with_seen(base, seen))
        slot = record.get("c13_slot")
        if isinstance(slot, Mapping):
            pooled.carbon.append(
                CarbonFile(
                    base.height,
                    _number(slot.get("slot")) or 0.0,
                    base.snr,
                    base.gate,
                    bool(slot.get("occupied")),
                )
            )
        twin = record.get("twin")
        pooled.twins.append(
            TwinFile(
                base.height,
                base.gate,
                _number(record.get("twin_ratio")),
                Seen.from_json(twin) if isinstance(twin, Mapping) else None,
            )
        )
        for entry in record.get("competitors") or []:
            ion = str(entry.get("ion") or "")
            if not ion:
                continue
            c_lines, c_seen = _packed_lines(entry.get("lines") or [])
            held = pooled.competitors.setdefault(
                ion,
                (
                    {
                        "ion": ion,
                        "list": entry.get("list"),
                        "channels": list(entry.get("channels") or []),
                    },
                    {},
                    [],
                ),
            )
            for label, line in c_lines.items():
                held[1].setdefault(label, line)
            held[2].append(_with_seen(base, c_seen))
    return pooled if pooled.files else None


def _with_seen(base: FileLines, seen: Mapping[str, Seen]) -> FileLines:
    return FileLines(
        base.sample, base.height, base.snr, base.gate, base.fwhm_mz, base.tol_mz, seen
    )


def batch_competitor_ions(anchor: Any) -> list[dict]:
    """The competitors of a batch peak's window record (MAS-1698), while it
    names the peak's reading, whose ion a line can be predicted of."""
    record = (getattr(anchor, "provenance", None) or {}).get(CALIBRATED_WINDOW_KEY)
    if not isinstance(record, dict) or not batch_checks_record_reads(
        record,
        anchor.consensus_ion_formula,
        anchor.consensus_formula,
        anchor.ionization_mechanism_id,
    ):
        return []
    competitors = record.get(BATCH_COMPETITORS)
    if not isinstance(competitors, dict):
        return []
    out = []
    for name in TESTED_LISTS:
        for entry in competitors.get(name) or []:
            ion = str(entry.get("ion") or "")
            if ion_charge(ion) is None or " line of " in ion:
                continue
            out.append(
                {
                    "ion": ion,
                    "list": name,
                    "channels": sorted(
                        {
                            str(reading.get("mechanism") or "")
                            for reading in entry.get("readings") or []
                        }
                    ),
                }
            )
    return out


def rule_c_count(anchor: Any) -> tuple[CarbonObserved | None, float, bool]:
    """Rule C's carbon count of a batch peak, where "Read batch checks" read
    one the contract's (c) reads: by area, over rule C's minimum of spectra,
    the slot occupied in no more than its share of them. Also the batch's
    bias by height, which the members' own 13C lines, read by height, are
    divided by where rule C reads no count; and whether rule C says the count
    cannot be read at all (the scan's edge, a 14N cluster beside its labelled
    twin), where (c) reads none."""
    vetoes = standing_vetoes(anchor) or {}
    record = vetoes.get(CARBON_COUNT)
    if not isinstance(record, Mapping):
        return None, 0.0, False
    bias = _number(record.get("bias_height")) or 0.0
    verdict = record.get("verdict")
    if verdict in ("scan_edge", "exempt_14N"):
        return None, bias, True
    count, n_used = _number(record.get("c_area")), int(record.get("n_used") or 0)
    occupied = _number(record.get("occupied")) or 0.0
    if count is not None and n_used >= RULE_C_NMIN and occupied <= C_OCC_MAX:
        return (
            CarbonObserved(
                count, _number(record.get("se_area")), n_used, CARBON_RULE_C
            ),
            bias,
            False,
        )
    return None, bias, False


def batch_carbon(
    anchor: Any, pooled: _Pooled, nmin: int, *, tof: bool
) -> CarbonObserved | None:
    """The carbon count (c) holds a batch peak's readings to, as the
    contract's ``carbon_counts`` reads it: none on a TOF or of an ion-only
    pair; rule C's where it reads one, and none where it says the count
    cannot be read (:func:`rule_c_count`); none of a 14N nitrate cluster on a
    labelled run; else its members' own 13C lines, divided by rule C's bias
    by height. Its members' runs say which pair is exempt
    (:func:`carbon_exempt`): they commit its formula, so they read its
    channel."""
    exempt = NO_CARBON_TOF if tof else pooled.c13_exempt
    if exempt in (NO_CARBON_TOF, NO_CARBON_ION_ONLY):
        return no_carbon(exempt)
    observed, bias, unreadable = rule_c_count(anchor)
    if observed is not None or unreadable:
        return observed
    if exempt:
        return no_carbon(exempt)
    return per_file_carbon(
        pooled.carbon,
        str(anchor.consensus_ion_formula or ""),
        float(anchor.mz or 0.0),
        nmin,
        bias,
    )


def batch_efficiency(
    pooled: Mapping[str, tuple[_Pooled, int]], *, orbitrap: bool = True
) -> dict[str, tuple[float, int]]:
    """A mode's line efficiency over its batch peaks' pooled members.

    :param pooled: Per batch peak, its pooled members and the mode's ``nmin``.
    """
    nmin = min((n for _p, n in pooled.values()), default=NMIN_FILES)
    return efficiency(
        [(list(p.lines.values()), p.files) for p, _n in pooled.values()],
        nmin,
        orbitrap=orbitrap,
    )


def _pool_by_mode(
    anchors: Sequence[Any], members: Mapping[str, Sequence[Member]]
) -> tuple[dict, dict, dict, dict]:
    """Each batch peak's pooled members (:func:`pool_members`), by its
    ionization mode, each mode's samples, and its ``nmin``: one where its
    peaks' members span one sample (a source of one file). A member whose run
    recorded no lines tests nothing and its sample is still one of the
    mode's files, as in ``level_competitors.batch_level_space``."""
    by_mode: dict[Any, dict[str, tuple[_Pooled, int]]] = defaultdict(dict)
    samples: dict[Any, set[str]] = defaultdict(set)
    pooled_of: dict[str, _Pooled] = {}
    for anchor in anchors:
        peak_members = members.get(anchor.batch_peak_id, ())
        samples[anchor.ionization_mode_id] |= {m.sample for m in peak_members}
        pooled = pool_members(peak_members)
        if pooled is not None:
            pooled_of[anchor.batch_peak_id] = pooled
    nmin_of = {
        mode: NMIN_ONE_FILE if len(held) <= 1 else NMIN_FILES
        for mode, held in samples.items()
    }
    for anchor in anchors:
        pooled = pooled_of.get(anchor.batch_peak_id)
        if pooled is not None:
            mode = anchor.ionization_mode_id
            by_mode[mode][anchor.batch_peak_id] = (pooled, nmin_of[mode])
    return pooled_of, by_mode, samples, nmin_of


def batch_line_tests(
    anchors: Sequence[Any],
    members: Mapping[str, Sequence[Member]],
    *,
    resolution=None,
) -> tuple[dict[str, dict], dict]:
    """Each batch peak's line tests over its samples, and the run's record.

    Per ionization mode of the batch, its efficiency over the mode's batch
    peaks, and its ``nmin`` (``line_tests.NMIN_ONE_FILE`` where its members
    span one sample, recorded or not). Per batch peak that reads a formula,
    the tests of :func:`pooled_tests`, (b) against the competitors of its
    window record and (c) against the count :func:`batch_carbon` reads.

    :param anchors: The batch's peaks that read a formula.
    :param members: Each one's members (:class:`Member`), by its id. A mode
        reads a TOF's lines where a member's run recorded its file as one.
    :param resolution: A resolving power the competitors' lines are predicted
        at; None predicts each fine-structure line, which test (b) sums
        within a line's width.
    :return: Per batch peak, its record; and the run's: each mode's
        efficiency and ``nmin``, and the counts.
    """
    started = time.monotonic()
    pooled_of, by_mode, samples, nmin_of = _pool_by_mode(anchors, members)
    tof_of = {
        mode: any(pooled.tof for pooled, _n in held.values())
        for mode, held in by_mode.items()
    }
    eff_of = {
        mode: batch_efficiency(held, orbitrap=not tof_of[mode])
        for mode, held in by_mode.items()
    }
    records: dict[str, dict] = {}
    lines_of_ion = LineCache(resolution)
    for anchor in anchors:
        pooled = pooled_of.get(anchor.batch_peak_id)
        if pooled is None:
            continue
        mode = anchor.ionization_mode_id
        tof = tof_of[mode]
        eff = {element: value for element, (value, _n) in eff_of[mode].items()}
        nmin = nmin_of[mode]
        observed = batch_carbon(anchor, pooled, nmin, tof=tof)
        ion = str(anchor.consensus_ion_formula or "")
        records[anchor.batch_peak_id] = pooled_tests(
            committed=(
                list(pooled.lines.values()),
                pooled.files,
                lines_of_ion(ion, tof=tof) or list(pooled.lines.values()),
            ),
            neutral=str(anchor.consensus_formula or ""),
            ion=ion,
            competitors=_batch_competitors(anchor, pooled, tof, lines_of_ion),
            eff=eff,
            nmin=nmin,
            observed=observed,
            twins=pooled.twins,
            orbitrap=not tof,
        )
    summary = {
        "modes": [
            {
                "ionization_mode_id": mode,
                "nmin": nmin_of[mode],
                "samples": len(samples[mode]),
                "efficiency": {
                    element: {"efficiency": round(value, 4), "readings": n}
                    for element, (value, n) in sorted(eff_of[mode].items())
                },
            }
            for mode in by_mode
        ],
        "peaks": len(records),
        "contradicted": sum(1 for r in records.values() if r["contradicted"]),
        "competitors_excluded": sum(len(r["excluded"]) for r in records.values()),
        "seconds": round(time.monotonic() - started, 2),
    }
    return records, summary


def _batch_competitors(
    anchor: Any, pooled: _Pooled, tof: bool, lines_of_ion: LineCache
) -> list[tuple[dict, list[Line], list[FileLines], list[Line]]]:
    """A batch peak's competitors: the lines its members' rows read of each,
    in the samples whose row listed it, and every line it predicts."""
    out = []
    for entry in batch_competitor_ions(anchor):
        held = pooled.competitors.get(entry["ion"])
        every = lines_of_ion(entry["ion"], tof=tof)
        if held is None:
            out.append((entry, [], [], every))
        else:
            out.append((entry, list(held[1].values()), held[2], every))
    return out


__all__ = [
    "ISOTOPE_LINES",
    "LineCache",
    "RUN_RECORD",
    "Member",
    "batch_carbon",
    "batch_line_tests",
    "carbon_exempt",
    "describe",
    "labelled_nitrate",
    "peak_roles",
    "pool_members",
    "pooled_tests",
    "probe",
    "record_isotope_lines",
    "rule_c_count",
]
