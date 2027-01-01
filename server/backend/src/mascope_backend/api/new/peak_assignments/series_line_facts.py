"""A batch peak's isotope lines read along the batch's series: facts.

On an Orbitrap batch the reference engine reads a reading's isotope lines as
positive facts along the batch's series, judged by the run's own band per
line and S/N, and reads the carbon counts its 13C line admits (its contract at
``v0.11.0b1``, section 5.3.1, "M10"). The test is
``mascope_tools.composition.series_lines``'s; this module finds the files and
the peaks it reads, and records what it says with no verdict on a tier or a
level (``docs/dev/assignment_levels.md``, "The fact map", step 4). The
batch's identification level reads it (``batch_level``), and step 4.2c's
stamps stay as they are.

**The series** is the batch ledger: the fold snaps every detected peak of a
sample to a batch peak, assigned or not, so a batch peak's members are its
trace through the batch, and the batch peak's reading is the batch's stamp on
each of them. Per batch peak that reads a formula, on an Orbitrap
(:func:`plan_readings`):

- **its files** are every member of it, whatever the member's own run
  committed there: the member's peak in its sample's peak list is the parent,
  its height and S/N read off that list;
- **a line** of its reading is read where the parent's peak places it, in the
  sample's match window (:func:`probe`): the tallest peak no artifact holds,
  free unless the batch reads it as another reading's own line (a batch peak
  reading another formula, no batch veto refuting it), a reagent's, or an
  isotope line of another ion; off the scan within
  ``line_tests.SCAN_MARGIN_DA`` of its edge, or where only artifacts stand,
  it is untestable;
- **the run's bands** per ionization mode, per line and bin of S/N, over the
  mode's readings no batch veto refutes (``batch_vetoes.standing_vetoes``:
  ``iso_veto`` or ``label_veto``), each band with its points, and the band a
  bin short of points falls back to;
- **its record** (:data:`SERIES_LINES` in its pair facts): per line its
  files pooled and tested, R and ``R_main``, the highest predicted S/N, the
  band that judged it and whether it is in band; the elements and lines the
  series test gives, split into the neutral's and the adduct's; and for the
  13C line in band, the carbon range it admits and whether it resolves the
  count. A batch peak none of whose members' peaks gives an S/N is not read
  (:data:`WHY_NO_SNR`): the contract's series without S/N, whose C the 13C
  gate gives (``isotope_line_facts``'s ``c13_gate``, per sample).

Where Mascope reads differently: the window is the sample's match window
about the line's merged centroid, as ``isotope_line_facts`` reads a line, not
the contract's height-dependent window about each member's span; the lines
are predicted at the resolving power the batch peak's frozen tolerance was
minted at; a sample whose run recorded no match window is read at the median
of the others'; and the labelled reagent's 14N line keeps the vote of
``isotope_line_facts``. A TOF batch peak is not read: its lines keep the
TOF test set.
"""

from __future__ import annotations

import asyncio
import math
import statistics
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.new.peak_assignments.batch_isotopologues import (
    Partition,
    partition_of,
)
from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    ROLE_ARTIFACT,
    ROLE_ISO_CHILD,
    ROLE_REAGENT,
    is_monoisotopic,
    role_name,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    resolution_from_tol_ppm,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    stamped_isotopologue_of_record,
)
from mascope_backend.api.new.peak_assignments.batch_vetoes import (
    ISO_VETO,
    LABEL_VETO,
    standing_vetoes,
)
from mascope_backend.api.new.peak_assignments.batch_window import channels_of
from mascope_backend.api.new.peak_assignments.isotope_line_facts import (
    candidate_lines,
)
from mascope_backend.api.new.peak_assignments.line_facts import predicted_envelope
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.model_readers import (
    _latest_in_app_run,
    _recorded_sample_model,
)
from mascope_backend.api.new.peak_assignments.row_terms import MEASUREMENT_MODEL_KEY
from mascope_backend.api.new.peak_assignments.sample_inputs import (
    load_sample_peaks,
    measured_mz_range,
)
from mascope_backend.db import BatchPeak, BatchPeakOccurrence, async_session
from mascope_backend.runtime import runtime
from mascope_tools.composition.batch_vetoes import CLASS_TOF, ion_counts
from mascope_tools.composition.line_model import HeightResolution
from mascope_tools.composition.line_tests import (
    ABSENT,
    FREE,
    MIN_LINE_RATIO,
    NITRATE_14N,
    NITRATE_15N,
    OCCUPIED,
    OFFSCAN,
    SCAN_MARGIN_DA,
    SHADOWED,
    Line,
    Seen,
    split_elements,
)
from mascope_tools.composition.measurement_model import LEGACY_SCORING_KEY
from mascope_tools.composition.series_lines import (
    C13_LABEL,
    C13_OPEN,
    Bands,
    SeriesPool,
    SeriesReading,
    calibrate,
    carbon_range,
    in_scope,
    judge,
    line_entry,
    range_text,
    resolved,
    series_matched,
    thresholds,
)


#: The record's key in a batch peak's pair facts, and the run's in its
#: summary.
SERIES_LINES = "series_lines"

#: Why a batch peak's lines were not read along the series.
WHY_TOF = "tof"
WHY_NO_FILE = "no_file_read"
WHY_NO_SNR = "no_snr"

#: What the batch says a sample's peak is (:class:`Stamp`).
KIND_ARTIFACT = "artifact"
KIND_READING = "reading"
KIND_REAGENT = "reagent"
KIND_LINE = "line"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


# --- What the batch reads ---------------------------------------------------------------


def reads_a_formula(anchor: Any) -> bool:
    """Whether a batch peak's reading commits a formula: a monoisotopic
    reading of one no source role accounts for, as the batch's level asks
    (``batch_level.reads_a_formula``)."""
    return (
        is_monoisotopic(anchor)
        and bool(anchor.consensus_formula)
        and not anchor.consensus_role
    )


def refuted(anchor: Any) -> bool:
    """Whether a batch veto refutes a batch peak's reading: an ``iso_veto``
    or a ``label_veto`` its standing batch checks carry, as the contract's
    ``refuted_readings`` reads them."""
    vetoes = standing_vetoes(anchor) or {}
    return bool(vetoes.get(ISO_VETO) or vetoes.get(LABEL_VETO))


@dataclass(frozen=True)
class Stamp:
    """What the batch says a sample's peak is: an artifact, a reading's own
    line (``batch_peak_id`` and its ``pair``), a reagent's, or an isotope line
    of the reading of ``owner``."""

    kind: str
    batch_peak_id: str | None = None
    pair: tuple[str, str] | None = None
    owner: str | None = None


def line_owner(anchor: Any) -> str | None:
    """The batch peak whose isotope line a batch peak reads, where the batch
    says so: the merged isotopologue it was folded under, or the parent step
    4.2c stamped it for."""
    if anchor.isotopologue_of:
        return str(anchor.isotopologue_of)
    record = stamped_isotopologue_of_record(anchor)
    return str(record["batch_peak_id"]) if record else None


def pair_of(anchor: Any, channels: Mapping[str, str]) -> tuple[str, str]:
    """A reading's pair: its neutral and its channel."""
    return (
        str(anchor.consensus_formula or ""),
        channels.get(str(anchor.ionization_mechanism_id), ""),
    )


def stamp_of(
    role: str | None,
    owner: str | None,
    anchor: Any,
    channels: Mapping[str, str],
) -> Stamp | None:
    """What a member's peak is, from the batch peak it folded into and its
    own role there, the strongest first: an artifact, a reading the batch
    commits, a reagent's, an isotope line; None for a peak nothing reads."""
    if role == ROLE_ARTIFACT or anchor.consensus_role == ROLE_ARTIFACT:
        return Stamp(KIND_ARTIFACT)
    if reads_a_formula(anchor):
        return Stamp(
            KIND_READING,
            batch_peak_id=anchor.batch_peak_id,
            pair=pair_of(anchor, channels),
        )
    if role == ROLE_REAGENT or anchor.consensus_role == ROLE_REAGENT:
        return Stamp(KIND_REAGENT)
    batch_owner = line_owner(anchor)
    if batch_owner is not None:
        return Stamp(KIND_LINE, owner=batch_owner)
    if role == ROLE_ISO_CHILD and owner:
        return Stamp(KIND_LINE, owner=str(owner))
    return None


@dataclass(frozen=True)
class Reading:
    """A batch peak the series reads.

    :ivar lines: Its reading's lines the test judges
        (``series_lines.in_scope``).
    :ivar ratio_main: Each line's main member's share, by its label.
    :ivar own: The pairs whose lines are its own: its own, and on the
        labelled nitrate its 14N twin's.
    """

    batch_peak_id: str
    ion: str
    neutral: str
    pair: tuple[str, str]
    partition: Partition
    lines: tuple[Line, ...]
    ratio_main: Mapping[str, float]
    own: frozenset[tuple[str, str]]
    refuted: bool
    n_c: int | None


class _Constant:
    """A resolving power that does not move with m/z."""

    def __init__(self, value: float) -> None:
        self.value = value

    def __call__(self, mz: float) -> float:
        return self.value


def _ratio_main(ion: str) -> dict[str, float]:
    """Each line's main member's share: the ion's lines one per isotopologue,
    by label, as deep as the lines are predicted; none for an ion the
    predictor cannot read, whose lines are then read against their whole
    share."""
    try:
        envelope = predicted_envelope(ion, MIN_LINE_RATIO, None)
    except (AttributeError, TypeError, ValueError):
        return {}
    if envelope is None:
        return {}
    _mzs, shares, labels = envelope
    return {str(label): float(share) for label, share in zip(labels, shares)}


def plan_readings(
    anchors: Iterable[Any], channels: Mapping[str, str]
) -> tuple[list[Reading], dict[str, str]]:
    """Every batch peak whose reading commits a formula, read on an Orbitrap;
    and why each other one is not read (a TOF's)."""
    readings = []
    skipped: dict[str, str] = {}
    lines_of: dict[tuple[str, float | None], list[Line]] = {}
    main_of: dict[str, dict[str, float]] = {}
    for anchor in sorted(anchors, key=lambda a: a.batch_peak_id):
        if not reads_a_formula(anchor):
            continue
        partition = partition_of(anchor)
        if partition[1] == CLASS_TOF:
            skipped[anchor.batch_peak_id] = WHY_TOF
            continue
        ion = str(anchor.consensus_ion_formula or "")
        power = resolution_from_tol_ppm(anchor.mz_tol_ppm)
        key = (ion, None if power is None else round(power))
        if key not in lines_of:
            resolution = None if power is None else HeightResolution(_Constant(power))
            lines_of[key] = [
                line
                for line in candidate_lines(ion, resolution, tof=False)
                if in_scope(line)
            ]
        if ion not in main_of:
            main_of[ion] = _ratio_main(ion)
        pair = pair_of(anchor, channels)
        own = {pair}
        if pair[1] == NITRATE_15N:
            own.add((pair[0], NITRATE_14N))
        n_c = ion_counts(ion).get("C")
        readings.append(
            Reading(
                anchor.batch_peak_id,
                ion,
                pair[0],
                pair,
                partition,
                tuple(lines_of[key]),
                {
                    line.label: main_of[ion][line.label]
                    for line in lines_of[key]
                    if line.label in main_of[ion]
                },
                frozenset(own),
                refuted(anchor),
                int(n_c) if n_c else None,
            )
        )
    return readings, skipped


# --- One sample ---------------------------------------------------------------------------


def occupied(
    stamp: Stamp | None,
    reading: Reading,
    refuted_ids: set[str],
    ions: Mapping[str, str],
) -> bool:
    """Whether a peak the batch stamps is another reading's: an unrefuted
    other reading's own line, a reagent's, or an isotope line of another
    ion."""
    if stamp is None:
        return False
    if stamp.kind == KIND_READING:
        return stamp.pair not in reading.own and stamp.batch_peak_id not in refuted_ids
    if stamp.kind == KIND_REAGENT:
        return True
    if stamp.kind == KIND_LINE:
        return (
            stamp.owner != reading.batch_peak_id
            and ions.get(stamp.owner or "") != reading.ion
        )
    return False


def probe(
    spectrum: SpectrumLines,
    stamps: Mapping[str, Stamp],
    line_mz: float,
    tol: float,
    is_occupied,
) -> Seen:
    """What a sample holds at one line of a reading: off its scan, shadowed
    where only artifacts stand in the window, else the tallest peak no
    artifact holds, occupied where ``is_occupied`` says its stamp is another
    reading's, or absent."""
    span = spectrum.span()
    if span is None or not (
        span[0] + SCAN_MARGIN_DA <= line_mz - tol
        and line_mz + tol <= span[1] - SCAN_MARGIN_DA
    ):
        return Seen(OFFSCAN)
    inside = spectrum.around(line_mz, tol)
    held = [
        entry
        for entry in inside
        if (stamps.get(entry[0]) or Stamp("")).kind != KIND_ARTIFACT
    ]
    if not held:
        return Seen(SHADOWED if inside else ABSENT)
    peak, _mz, height = max(held, key=lambda entry: entry[2])
    return Seen(OCCUPIED if is_occupied(stamps.get(peak)) else FREE, height)


@dataclass
class SampleSeries:
    """What one sample gives the series: its peaks, and the match window its
    run read lines in (ppm), None where it recorded none."""

    spectrum: SpectrumLines
    tol_ppm: float | None


def read_sample(
    pools: Mapping[tuple[str, str], SeriesPool],
    parents: Sequence[tuple[Reading, str]],
    series: SampleSeries,
    stamps: Mapping[str, Stamp],
    tol_ppm: float,
    refuted_ids: set[str],
    ions: Mapping[str, str],
) -> list[tuple[str, bool]]:
    """Add one sample to its readings' pools: each reading's member there is
    the parent, each line read where it places it, in the files the pool
    takes. Returns the batch peaks whose member it read, each with whether
    its peak gave an S/N."""
    spectrum = series.spectrum
    read = []
    for reading, parent_peak in parents:
        found = spectrum.peak(parent_peak)
        if found is None:
            continue
        mz, height = found
        snr = spectrum.of(parent_peak).snr
        read.append((reading.batch_peak_id, snr is not None))
        for line in reading.lines:
            pool = pools[(reading.batch_peak_id, line.label)]
            seen = None
            if pool.pools(height, snr):
                line_mz = mz + line.offset
                seen = probe(
                    spectrum,
                    stamps,
                    line_mz,
                    line_mz * tol_ppm * 1e-6,
                    lambda stamp: occupied(stamp, reading, refuted_ids, ions),
                )
            pool.add(height, snr, seen)
    return read


def match_window(config: dict | None) -> float | None:
    """The match window a run's model record says its lines were matched in
    (``run_snapshot.scoring_snapshot``), or its older scoring snapshot's."""
    model = (config or {}).get(MEASUREMENT_MODEL_KEY)
    scoring = (
        model.get("scoring")
        if isinstance(model, dict)
        else (config or {}).get(LEGACY_SCORING_KEY)
    )
    value = _number((scoring or {}).get("mz_tolerance_ppm"))
    return value if value is not None and value > 0 else None


async def _sample_series(sample_item_id: str) -> SampleSeries | None:
    """A sample's peaks and its run's match window; None where its peak list
    cannot be read, which reads nothing of it."""
    try:
        sample = await fetch_sample(sample_item_id)
        frame = await asyncio.to_thread(load_sample_peaks, sample)
        mz_range = measured_mz_range(sample)
    except Exception as exc:  # noqa: BLE001 - the series is best-effort
        runtime.logger.debug(
            f"The series line test reads no peak list for sample "
            f"'{sample_item_id}': {exc}"
        )
        return None
    if frame is None or frame.empty:
        return None
    run_id, config = await _latest_in_app_run(sample_item_id)
    if run_id is None:
        config = await _recorded_sample_model(sample_item_id)
    return SampleSeries(
        SpectrumLines.from_peaks(frame, None, mz_range), match_window(config)
    )


# --- The batch ------------------------------------------------------------------------------


@dataclass
class _Series:
    """The batch's series as the test reads it: each sample's stamped peaks
    and each reading's member there."""

    stamps: dict[str, dict[str, Stamp]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    parents: dict[str, list[tuple[Reading, str]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    files: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    read: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    snr: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def series_of(
    rows: Iterable[Any],
    anchors_by_id: Mapping[str, Any],
    readings: Sequence[Reading],
    channels: Mapping[str, str],
) -> _Series:
    """Each sample's stamped peaks and its readings' members, from the
    batch's occurrences (``batch_peak_id``, ``sample_item_id``,
    ``sample_peak_id``, ``role``, ``owner_batch_peak_id``)."""
    by_id = {reading.batch_peak_id: reading for reading in readings}
    series = _Series()
    for row in rows:
        anchor = anchors_by_id.get(row.batch_peak_id)
        if anchor is None:
            continue
        sample, peak = str(row.sample_item_id), str(row.sample_peak_id)
        stamp = stamp_of(role_name(row.role), row.owner_batch_peak_id, anchor, channels)
        if stamp is not None:
            series.stamps[sample][peak] = stamp
        reading = by_id.get(row.batch_peak_id)
        if reading is not None:
            series.parents[sample].append((reading, peak))
            series.files[reading.batch_peak_id] += 1
    return series


async def _occurrences(sample_batch_id: str) -> list[Any]:
    """Every member of the batch: its batch peak, sample, peak, own role and
    the batch peak its owner folded into."""
    async with async_session() as session:
        return list(
            (
                await session.execute(
                    select(
                        BatchPeakOccurrence.batch_peak_id,
                        BatchPeakOccurrence.sample_item_id,
                        BatchPeakOccurrence.sample_peak_id,
                        BatchPeakOccurrence.role,
                        BatchPeakOccurrence.owner_batch_peak_id,
                    )
                    .join(
                        BatchPeak,
                        BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                    )
                    .where(BatchPeak.sample_batch_id == sample_batch_id)
                )
            ).all()
        )


def _windows(windows: Mapping[str, float | None]) -> tuple[dict[str, float], int]:
    """Each sample's match window, the median of the others' where its run
    recorded none; and how many took the median."""
    known = [w for w in windows.values() if w is not None]
    if not known:
        return {}, 0
    fallback = statistics.median(known)
    return (
        {sample: w if w is not None else fallback for sample, w in windows.items()},
        sum(1 for w in windows.values() if w is None),
    )


def _efficiency(record: Mapping | None) -> dict[Any, dict[str, float]]:
    """Each ionization mode's line efficiency from the batch's line tests'
    record (``isotope_line_facts.batch_line_tests``)."""
    out: dict[Any, dict[str, float]] = {}
    for mode in (record or {}).get("modes") or []:
        out[mode.get("ionization_mode_id")] = {
            element: entry["efficiency"]
            for element, entry in (mode.get("efficiency") or {}).items()
            if _number((entry or {}).get("efficiency")) is not None
        }
    return out


def peak_record(
    reading: Reading,
    pools: Mapping[tuple[str, str], SeriesPool],
    bands: Bands,
    eff: Mapping[str, float],
    files: int,
    files_read: int,
    files_snr: int,
) -> dict:
    """A batch peak's series record (the module's docstring): its members,
    of those the ones whose sample was read, and of those the ones whose
    peak gave an S/N."""
    entries = []
    judged = []
    c13: dict | None = None
    for line in reading.lines:
        pool = pools[(reading.batch_peak_id, line.label)]
        found: SeriesReading = pool.reading()
        ok, what, judging = judge(found, line, bands, eff)
        judged.append((line, ok))
        if found.pooled:
            entries.append(
                line_entry(
                    line, found, ok, what, judging, reading.ratio_main.get(line.label)
                )
            )
        if line.label == C13_LABEL:
            c13 = {"in_band": ok, "carbon_count": reading.n_c}
            if ok:
                counts = carbon_range(found, line, bands, eff, reading.n_c)
                exact = resolved(counts, reading.n_c)
                c13.update(
                    range=range_text(counts),
                    resolved=exact,
                    fact=C13_LABEL if exact else C13_OPEN,
                )
    elements, labels = series_matched(judged)
    out: dict = {
        "read": True,
        "files": files,
        "files_read": files_read,
        "files_snr": files_snr,
        "in_scope": len(reading.lines),
        "lines": entries,
        "matched": {
            **split_elements(elements, ion_counts(reading.neutral)),
            "lines": labels,
        },
        "refuted": reading.refuted,
    }
    if c13 is not None:
        out["c13"] = c13
    return out


def calibration_points(
    readings: Iterable[Reading], pools: Mapping[tuple[str, str], SeriesPool]
) -> list[tuple[str, float, float]]:
    """The run's calibration points: each unrefuted reading's lines read
    testable (``series_lines.calibrate`` keeps those at a positive R)."""
    out = []
    for reading in readings:
        if reading.refuted:
            continue
        for line in reading.lines:
            found = pools[(reading.batch_peak_id, line.label)].reading()
            if found.testable:
                out.append((line.label, float(found.s_max), float(found.r)))
    return out


def unread(series: _Series, key: str) -> dict | None:
    """Why a batch peak's series is not read, where it is not: no member's
    sample could be read, or no member's peak gave an S/N."""
    if not series.read.get(key):
        return {"read": False, "why": WHY_NO_FILE, "files": series.files.get(key, 0)}
    if not series.snr.get(key):
        return {
            "read": False,
            "why": WHY_NO_SNR,
            "files": series.files[key],
            "files_read": series.read[key],
        }
    return None


def judge_series(
    readings: Sequence[Reading],
    pools: Mapping[tuple[str, str], SeriesPool],
    series: _Series,
    efficiency: Mapping[Any, Mapping[str, float]],
) -> tuple[dict[str, dict], list[dict]]:
    """Each reading's record, and each partition's bands, calibrated over
    the partition's readings."""
    by_partition: dict[Partition, list[Reading]] = defaultdict(list)
    for reading in readings:
        by_partition[reading.partition].append(reading)
    records: dict[str, dict] = {}
    modes = []
    for partition in sorted(by_partition, key=lambda p: (str(p[0]), str(p[1]))):
        held = by_partition[partition]
        bands = calibrate(calibration_points(held, pools))
        eff = dict(efficiency.get(partition[0]) or {})
        for reading in held:
            key = reading.batch_peak_id
            records[key] = unread(series, key) or peak_record(
                reading,
                pools,
                bands,
                eff,
                series.files[key],
                series.read[key],
                series.snr[key],
            )
        modes.append(
            {
                "ionization_mode_id": partition[0],
                "instrument_type": partition[1],
                "readings": len(held),
                "calibration_readings": len(
                    {r.batch_peak_id for r in held if not r.refuted}
                ),
                "points": sum(sum(n) for n in bands.points.values()),
                "bands": bands.to_json(),
                "efficiency": {k: round(v, 4) for k, v in sorted(eff.items())},
            }
        )
    return records, modes


async def batch_series_lines(
    sample_batch_id: str,
    anchors: Sequence[Any],
    line_tests: Mapping | None = None,
) -> tuple[dict[str, dict], dict]:
    """Each batch peak's series record, and the run's.

    :param sample_batch_id: The batch.
    :param anchors: Every batch peak of it, as the level stage read them.
    :param line_tests: The batch's line tests' run record, whose efficiency
        per ionization mode the fixed band reads.
    :return: Per batch peak that reads a formula, its record; and the run's:
        each mode's bands, the samples read, the counts.
    """
    started = time.monotonic()
    anchors_by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    channels = await channels_of(
        {str(a.ionization_mechanism_id) for a in anchors if a.ionization_mechanism_id}
    )
    readings, skipped = plan_readings(anchors, channels)
    records: dict[str, dict] = {
        anchor_id: {"read": False, "why": why} for anchor_id, why in skipped.items()
    }
    summary: dict = {"thresholds": thresholds(), "readings": len(readings)}
    if readings:
        rows = await _occurrences(sample_batch_id)
        series = series_of(rows, anchors_by_id, readings, channels)
        ions = {
            anchor_id: str(anchor.consensus_ion_formula or "")
            for anchor_id, anchor in anchors_by_id.items()
        }
        refuted_ids = {r.batch_peak_id for r in readings if r.refuted}
        pools = {
            (reading.batch_peak_id, line.label): SeriesPool(
                line, reading.ratio_main.get(line.label)
            )
            for reading in readings
            for line in reading.lines
        }
        loaded = {}
        for sample in sorted(series.parents):
            loaded[sample] = await _sample_series(sample)
        windows, by_median = _windows(
            {s: found.tol_ppm for s, found in loaded.items() if found is not None}
        )
        parents_read = 0
        for sample, found in loaded.items():
            if found is None or sample not in windows:
                continue
            read_in = await asyncio.to_thread(
                read_sample,
                pools,
                series.parents[sample],
                found,
                series.stamps.get(sample, {}),
                windows[sample],
                refuted_ids,
                ions,
            )
            for key, has_snr in read_in:
                series.read[key] += 1
                series.snr[key] += has_snr
            parents_read += len(read_in)
        found_records, modes = await asyncio.to_thread(
            judge_series, readings, pools, series, _efficiency(line_tests)
        )
        records.update(found_records)
        summary.update(
            samples=len(series.parents),
            samples_read=sum(
                1 for s, found in loaded.items() if found is not None and s in windows
            ),
            samples_window_by_median=by_median,
            parents_read=parents_read,
            modes=modes,
        )
    read = [r for r in records.values() if r.get("read")]
    summary.update(
        peaks=len(records),
        peaks_read=len(read),
        peaks_no_snr=sum(1 for r in records.values() if r.get("why") == WHY_NO_SNR),
        c13_in_band=sum(1 for r in read if (r.get("c13") or {}).get("in_band")),
        c13_resolved=sum(1 for r in read if (r.get("c13") or {}).get("resolved")),
        seconds=round(time.monotonic() - started, 2),
    )
    return records, summary


def describe(summary: Mapping) -> str:
    """One line of the run's record, for its log."""
    return (
        f"series line test: {summary.get('peaks_read', 0)} of "
        f"{summary.get('peaks', 0)} batch peaks read over "
        f"{summary.get('samples_read', 0)} samples, 13C in band in "
        f"{summary.get('c13_in_band', 0)} ({summary.get('c13_resolved', 0)} "
        f"resolving the carbon count; {summary.get('seconds', 0)} s)"
    )


__all__ = [
    "SERIES_LINES",
    "Reading",
    "SampleSeries",
    "Stamp",
    "batch_series_lines",
    "describe",
    "judge_series",
    "match_window",
    "occupied",
    "peak_record",
    "plan_readings",
    "probe",
    "read_sample",
    "reads_a_formula",
    "refuted",
    "series_of",
    "stamp_of",
    "unread",
]
