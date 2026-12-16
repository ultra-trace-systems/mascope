"""The batch's isotope vetoes and its 13C carbon count, as facts.

What a batch can say against a batch peak's reading, and the one positive
fact rule C gives it, read off the ledger's members and recorded with no
verdict on a tier or a level: the facts of ``docs/dev/assignment_levels.md``
("The fact map", step 0 and step 4), the reference's batch vetoes
(``iso_veto``, ``label_veto``) under its own names. The rules are the
library's (``mascope_tools.composition.batch_vetoes``); this module finds the
lines each reads and records what they say. Nothing reads them yet: the
identification level does (MAS-1634).

Per committed monoisotopic batch peak (``batch_isotopologues.is_parent``):

- **rule C** (``carbon_count``), on an Orbitrap: the carbon count its 13C
  line reads by area and by height over the samples it is predicted at S/N 10
  in, with its se, the veto's verdict, and section 8's fact at the strict bar
  with the carbon range;
- **REQ** (``required_line``): each element-signature line (81Br, 37Cl, 34S,
  29Si, 30Si) the ion must show, read along its samples, absent or not;
- **HIGH** (``line_too_high``): the line at a heavy spacing too high for the
  formula, or the guard that says it is no such line.

Per 14N nitrate reading on a labelled-nitrate batch, the label's refutations
of the line (``label_line``): in excess of its 15N partner against the
batch's cluster ratio (the median 14N/15N of the CHO clusters committed on
the labelled nitrate, the pair under test and any shadow left out), its
partner absent, or the 13C shadow of the ion 8.1 mDa above it, and whether
the line is alien.
A labelled reading whose 14N twin is missing (``batch_checks``' twin read
``absent``) carries the fourth, ``no_twin``.

Each batch peak also lists the vetoes it carries under the contract's names
(``iso_veto``: ``C``, ``REQ``, ``HIGH``, ``SAT``, ``WD``; ``label_veto``), and
for ``SAT`` and ``WD`` the Mascope record that stands for each
(:func:`handed_vetoes`): step 4.2f's strip (``merged_isotopologue_of``), and
a stamp as another batch peak's 37Cl or 81Br line that the reading's own ion
cannot make (:func:`stamped_as`). Both are served only while the record they
stood on still stands (:func:`standing_vetoes`).

"Read batch checks" (``batch_checks``) reads them in its run and writes them
in its record, under :data:`VETOES_KEY`; the record it serves leaves them out
(``batch_stage_records.standing_batch_checks_record``), and
:func:`standing_vetoes` reads them.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.new.peak_assignments.batch_isotopologues import (
    CentreIndex,
    Member,
    Partition,
    Trace,
    is_parent,
    partition_of,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    resolution_from_tol_ppm,
    stamped_isotopologue_of_record,
    standing_diagnostic_isotopologues_record,
    standing_merged_isotopologue_of_record,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    VETOES_KEY,
    batch_checks_record_of,
    batch_checks_record_reads,
)
from mascope_backend.api.new.peak_assignments.sample_inputs import load_sample_peaks
from mascope_backend.runtime import runtime
from mascope_tools.composition.batch_checks import HALOGEN_LINES
from mascope_tools.composition.batch_vetoes import (
    CLASS_ORBITRAP,
    CLASS_TOF,
    D13C,
    DELTA_15N,
    HIGH_OFFSETS,
    HIGH_TOL_PPM,
    HIGH_TOO_HIGH,
    LABEL_NO_TWIN,
    REQ_ABSENT,
    REQ_BLEND_FWHM,
    SIGNATURE_ELEMENT,
    CarbonReading,
    CarbonSpectrum,
    HighSpectrum,
    LineSpectrum,
    ShadowReading,
    carbon_bias,
    cluster_neutral,
    cluster_ratio,
    expected_m2,
    high_verdict,
    ion_counts,
    judge_carbon_count,
    line_efficiency,
    read_carbon_count,
    read_high_line,
    read_label_line,
    read_required_line,
    read_shadow,
    reference_ratios,
    required_lines,
    required_verdict,
    shadow_ion,
)
from mascope_tools.composition.diagnostic_isotopologues import (
    DiagnosticIsotopologue,
    ion_charge,
)
from mascope_tools.composition.envelope_tolerance import (
    DEFAULT_TOLERANCE,
    EnvelopeTolerance,
)
from mascope_tools.composition.mechanism_notation import mechanism_key
from mascope_tools.composition.utils import formula_identity


#: The facts, each also its key in the record.
CARBON_COUNT = "carbon_count"
REQUIRED_LINE = "required_line"
LINE_TOO_HIGH = "line_too_high"
LABEL_LINE = "label_line"

#: The lists of vetoes a batch peak carries under the contract's names.
ISO_VETO = "iso_veto"
LABEL_VETO = "label_veto"

#: The contract's names of the isotope vetoes, and the record each stands on:
#: the three this module reads, and the two Mascope's records stand for.
CHECK_C = "C"
CHECK_REQ = "REQ"
CHECK_HIGH = "HIGH"
CHECK_SAT = "SAT"
CHECK_WD = "WD"
CHECK_RECORDS = {
    CHECK_C: CARBON_COUNT,
    CHECK_REQ: REQUIRED_LINE,
    CHECK_HIGH: LINE_TOO_HIGH,
    CHECK_SAT: "merged_isotopologue_of",
    CHECK_WD: "stamped_as",
}

#: Where the label twin's ``absent`` verdict is recorded (``batch_checks``).
LABEL_TWIN = "label_twin"

#: The halogen lines a stamp refutes a halogen-free reading by, by label.
HALOGEN_ELEMENTS = {label: element for element, label in HALOGEN_LINES.items()}

#: The 14N nitrate cluster, the channel whose line the label refutes, and the
#: labelled one, whose CHO clusters set the batch's cluster ratio.
NITRATE_14N = mechanism_key("[M+NO3]-")
NITRATE_15N = mechanism_key("[M+^NO3]-")

#: The batch's tally of what it read, and of each veto.
_COUNTS = (
    "carbon_read",
    "carbon_agree",
    "carbon_contradict",
    "carbon_fact",
    "required_read",
    "required_absent",
    "high_read",
    "high_too_high",
    "label_lines",
    "label_refuted",
    "alien",
    "no_twin",
    "sat",
    "wd",
)


# --- the handed vetoes ----------------------------------------------------------


def stamped_as(anchor: Any, anchors_by_id: dict[str, Any]) -> Optional[dict]:
    """Where an anchor was stamped as another batch peak's 37Cl or 81Br line,
    while that stamp stands: its parent's standing diagnostic isotopologues
    record, of the same stamping run, names the anchor as that line, stamped.
    None otherwise."""
    stamp = stamped_isotopologue_of_record(anchor)
    if stamp is None or stamp.get("label") not in HALOGEN_ELEMENTS:
        return None
    parent = anchors_by_id.get(stamp["batch_peak_id"])
    record = (
        standing_diagnostic_isotopologues_record(parent) if parent is not None else None
    )
    if record is None or record.get("batch_peak_run_id") != stamp.get(
        "batch_peak_run_id"
    ):
        return None
    if not any(
        isinstance(entry, dict)
        and entry.get("stamped")
        and entry.get("label") == stamp["label"]
        and entry.get("batch_peak_id") == anchor.batch_peak_id
        for entry in record.get("predicted") or []
    ):
        return None
    return {
        "label": stamp["label"],
        "element": HALOGEN_ELEMENTS[stamp["label"]],
        "parent_batch_peak_id": stamp["batch_peak_id"],
        "parent_formula": parent.consensus_formula,
        "parent_ion_formula": parent.consensus_ion_formula,
        "n_stamped": len(stamp.get("stamps") or {}),
        "batch_peak_run_id": stamp.get("batch_peak_run_id"),
    }


def handed_vetoes(anchor: Any, anchors_by_id: dict[str, Any]) -> list[dict]:
    """The vetoes Mascope's own records stand for, under the contract's names.

    ``SAT``, a line another merged ion's isotopologue at its ratio: step
    4.2f's strip, while it stands (``merged_isotopologue_of``; the reading it
    displaced is the one vetoed). ``WD``, a reading that is another trace's
    isotope line: a stamp as another batch peak's 37Cl or 81Br line the
    anchor's own reading cannot make (:func:`stamped_as`), which is the part
    of the contract's withdrawal Mascope records; a batch peak that reads no
    formula withdraws nothing.
    """
    vetoes = []
    strip = standing_merged_isotopologue_of_record(anchor)
    if strip is not None:
        displaced = strip.get("displaced") or {}
        vetoes.append(
            {
                "check": CHECK_SAT,
                "record": CHECK_RECORDS[CHECK_SAT],
                "label": strip.get("label"),
                "parent_batch_peak_id": strip.get("batch_peak_id"),
                "formula": displaced.get("formula"),
                "ion_formula": displaced.get("ion_formula"),
            }
        )
    stamp = stamped_as(anchor, anchors_by_id) if anchor.consensus_formula else None
    if stamp is not None and not ion_counts(anchor.consensus_ion_formula).get(
        stamp["element"], 0
    ):
        vetoes.append(
            {
                "check": CHECK_WD,
                "record": CHECK_RECORDS[CHECK_WD],
                "label": stamp["label"],
                "parent_batch_peak_id": stamp["parent_batch_peak_id"],
                "batch_peak_run_id": stamp["batch_peak_run_id"],
                "formula": anchor.consensus_formula,
                "ion_formula": anchor.consensus_ion_formula,
            }
        )
    return vetoes


def handed_stands(veto: dict, anchor: Any) -> bool:
    """Whether a handed veto's record still stands on the anchor: ``SAT``'s
    strip names the same parent and line, ``WD``'s stamp the same parent,
    line and stamping run. Another veto always stands."""
    if veto.get("check") == CHECK_SAT:
        record = standing_merged_isotopologue_of_record(anchor)
        keys = ("batch_peak_id", "label")
    elif veto.get("check") == CHECK_WD:
        record = stamped_isotopologue_of_record(anchor)
        keys = ("batch_peak_id", "label", "batch_peak_run_id")
    else:
        return True
    named = {**veto, "batch_peak_id": veto.get("parent_batch_peak_id")}
    return record is not None and all(record.get(k) == named.get(k) for k in keys)


# --- the plan -------------------------------------------------------------------


@dataclass
class ParentPlan:
    """A committed monoisotopic batch peak, and the lines its checks read.

    :ivar klass: Its partition's instrument type.
    :ivar c13: The batch peak at its 13C line, where one stands.
    :ivar required: Each required line and the batch peak there.
    :ivar high: Each heavy spacing and the batch peak there.
    :ivar scan_edge: Whether it sits under its partition's lowest m/z plus
        1 Da.
    :ivar exempt: Whether it is a 14N nitrate cluster on a labelled batch.
    :ivar blends: On a TOF-class partition, each required line's FWHM and
        the batch peaks within reach of it, but the parent: what its blend
        guard reads.
    """

    trace: Trace
    klass: Optional[str]
    c13: Optional[Trace] = None
    required: list[tuple[DiagnosticIsotopologue, Optional[Trace]]] = field(
        default_factory=list
    )
    high: dict[str, Optional[Trace]] = field(default_factory=dict)
    scan_edge: bool = False
    exempt: bool = False
    blends: dict[str, tuple[float, list[Trace]]] = field(default_factory=dict)


@dataclass
class LabelPlan:
    """A 14N nitrate reading on a labelled batch, and its partners.

    :ivar partner: The batch peak at its 15N partner, where one stands.
    :ivar shadow: The committed ion 8.1 mDa above, and the batch peak at its
        13C line, on an Orbitrap.
    :ivar references: The partition's cluster references
        (:func:`cluster_references`).
    """

    trace: Trace
    partner: Optional[Trace] = None
    shadow: Optional[tuple[Trace, Optional[Trace]]] = None
    references: list[tuple[Trace, Optional[Trace]]] = field(default_factory=list)


@dataclass
class VetoPlan:
    traces: dict[str, Trace] = field(default_factory=dict)
    parents: list[ParentPlan] = field(default_factory=list)
    labels: list[LabelPlan] = field(default_factory=list)


def _near(index: CentreIndex, trace: Trace, offset: float) -> Optional[Trace]:
    """The batch peak at ``offset`` (Da) above a trace's ion, per its charge."""
    charge = ion_charge(trace.anchor.consensus_ion_formula) or 1
    return index.find(
        trace.centre + offset / abs(charge), exclude=trace.anchor.batch_peak_id
    )


def _high_lines(
    index: CentreIndex, trace: Trace, klass: Optional[str]
) -> dict[str, Optional[Trace]]:
    """Each heavy spacing's batch peak, within HIGH's position window."""
    charge = abs(ion_charge(trace.anchor.consensus_ion_formula) or 1)
    window = HIGH_TOL_PPM.get(klass or "", HIGH_TOL_PPM[CLASS_ORBITRAP])
    lines = {}
    for label, spacing in HIGH_OFFSETS.items():
        target = trace.centre + spacing / charge
        line = index.find(target, exclude=trace.anchor.batch_peak_id)
        if line is not None and abs(line.centre - target) / target * 1e6 > window:
            line = None
        lines[label] = line
    return lines


def _ion_key(ion_formula: Optional[str]) -> Optional[str]:
    """An ion's identity, however it was spelled: its composition and charge."""
    charge = ion_charge(ion_formula or "")
    if not charge:
        return None
    body = str(ion_formula).strip().rstrip("+-").strip()
    return f"{formula_identity(body)}{'+' if charge > 0 else '-'}{abs(charge)}"


def plan_parent(
    trace: Trace, index: CentreIndex, klass: Optional[str], lowest: float
) -> ParentPlan:
    """A parent's lines: its 13C line, its required lines, its heavy
    spacings."""
    anchor = trace.anchor
    plan = ParentPlan(trace=trace, klass=klass, scan_edge=trace.centre < lowest + 1.0)
    if klass == CLASS_ORBITRAP:
        plan.c13 = _near(index, trace, D13C)
    resolution = resolution_from_tol_ppm(anchor.mz_tol_ppm)
    for line in required_lines(anchor.consensus_ion_formula, resolution, klass):
        target = trace.centre + line.mz_offset
        plan.required.append((line, index.find(target, exclude=anchor.batch_peak_id)))
        if klass == CLASS_TOF and resolution:
            fwhm = target / resolution
            # A trace's members scatter about its centre: look a FWHM wider.
            reach = (REQ_BLEND_FWHM + 1.0) * fwhm
            plan.blends[line.label] = (
                fwhm,
                index.between(target - reach, target + reach, anchor.batch_peak_id),
            )
    plan.high = _high_lines(index, trace, klass)
    return plan


def plan_label(
    trace: Trace, index: CentreIndex, klass: Optional[str], by_ion: dict[str, Trace]
) -> LabelPlan:
    """A 14N nitrate reading's 15N partner, a 15N spacing above, and the ion
    it could shadow."""
    plan = LabelPlan(trace, _near(index, trace, DELTA_15N))
    shadowed = by_ion.get(_ion_key(shadow_ion(trace.anchor.consensus_ion_formula)))
    if klass == CLASS_ORBITRAP and shadowed is not None:
        plan.shadow = (shadowed, _near(index, shadowed, D13C))
    return plan


def _notation_key(anchor: Any, notation_by_id: dict[str, str]) -> Optional[str]:
    notation = notation_by_id.get(anchor.ionization_mechanism_id or "")
    return mechanism_key(notation) if notation else None


def cluster_references(
    parents: list[Trace], index: CentreIndex, notation_by_id: dict[str, str]
) -> list[tuple[Trace, Optional[Trace]]]:
    """A partition's candidates to set the cluster ratio: each committed
    reading on the labelled nitrate whose neutral is CHO, and the batch peak
    at its 14N line, a 15N spacing below. Which of them is a reference is
    read with the peak lists (:func:`plan_cluster_ratio`)."""
    return [
        (trace, _near(index, trace, -DELTA_15N))
        for trace in sorted(parents, key=lambda t: t.anchor.batch_peak_id)
        if "^" in (trace.anchor.consensus_ion_formula or "")
        and _notation_key(trace.anchor, notation_by_id) == NITRATE_15N
        and cluster_neutral(trace.anchor.consensus_formula)
    ]


def plan_vetoes(traces: dict[str, Trace], notation_by_id: dict[str, str]) -> VetoPlan:
    """Every veto the batch can read, before the peak lists are read.

    :param traces: Anchor id -> its trace (``batch_checks.Plan.traces``).
    :param notation_by_id: Mechanism id -> its notation.
    """
    plan = VetoPlan(traces=traces)
    by_partition: dict[Partition, list[Trace]] = defaultdict(list)
    for trace in traces.values():
        by_partition[partition_of(trace.anchor)].append(trace)
    for (_, klass), members in sorted(
        by_partition.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))
    ):
        index = CentreIndex(members)
        lowest = min(trace.centre for trace in members)
        parents = [trace for trace in members if is_parent(trace.anchor)]
        labelled = any("^" in (t.anchor.consensus_ion_formula or "") for t in members)
        by_ion = {_ion_key(t.anchor.consensus_ion_formula): t for t in parents}
        references = (
            cluster_references(parents, index, notation_by_id) if labelled else []
        )
        for trace in sorted(parents, key=lambda t: t.anchor.batch_peak_id):
            parent = plan_parent(trace, index, klass, lowest)
            nitrate = _notation_key(trace.anchor, notation_by_id) == NITRATE_14N
            parent.exempt = labelled and nitrate
            plan.parents.append(parent)
            if labelled and nitrate:
                label = plan_label(trace, index, klass, by_ion)
                label.references = references
                plan.labels.append(label)
    return plan


def needed_peaks(plan: VetoPlan) -> dict[str, set[str]]:
    """Sample -> the peaks whose S/N and area the reading reads: every
    parent's, and every line's in the samples holding its parent."""
    needed: dict[str, set[str]] = defaultdict(set)

    def add(trace: Trace, lines: Iterable[Optional[Trace]]) -> None:
        for sample, member in trace.members.items():
            needed[sample].add(member.sample_peak_id)
            for line in lines:
                if line is not None and sample in line.members:
                    needed[sample].add(line.members[sample].sample_peak_id)

    for parent in plan.parents:
        add(
            parent.trace,
            [parent.c13, *(line for _, line in parent.required), *parent.high.values()],
        )
    return dict(needed)


# --- the reading ------------------------------------------------------------------


@dataclass(frozen=True)
class PeakValue:
    """What a sample's peak list says of one peak: its signal-to-noise and
    its area, each None where it records none."""

    snr: Optional[float] = None
    area: Optional[float] = None


def _number(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


async def _sample_values(sample_item_id: str, peaks: set[str]) -> dict[str, PeakValue]:
    """Some of a sample's peaks off its peak list; none where it cannot be
    read, which reads nothing."""
    try:
        sample = await fetch_sample(sample_item_id)
        frame = await asyncio.to_thread(load_sample_peaks, sample)
    except Exception as exc:  # noqa: BLE001 - the values are best-effort
        runtime.logger.debug(
            f"Batch checks read no peak list for sample '{sample_item_id}': {exc}"
        )
        return {}
    wanted = frame[frame["sample_peak_id"].isin(peaks)]
    snr = (
        wanted["signal_to_noise"]
        if "signal_to_noise" in frame.columns
        else [None] * len(wanted)
    )
    area = wanted["area"] if "area" in frame.columns else [None] * len(wanted)
    return {
        str(peak_id): PeakValue(_number(s), _number(a))
        for peak_id, s, a in zip(wanted["sample_peak_id"], snr, area)
    }


async def read_peak_values(
    needed: dict[str, set[str]],
) -> dict[str, dict[str, PeakValue]]:
    """Sample -> peak -> its peak list's values, for the peaks a reading
    reads."""
    return {
        sample: await _sample_values(sample, peaks)
        for sample, peaks in sorted(needed.items())
    }


def _occupied(member: Optional[Member], line: Optional[Trace], parent_id: str) -> bool:
    """Whether a line's member is another reading's there: an ion read as its
    own, or another parent's isotope line."""
    if member is None or line is None:
        return False
    if member.role == ROLE_M0:
        return is_parent(line.anchor)
    return member.role == ROLE_ISO_CHILD and member.owner_batch_peak_id not in (
        None,
        parent_id,
    )


@dataclass
class _Values:
    peaks: dict[str, dict[str, PeakValue]]
    tolerances: dict[str, EnvelopeTolerance]

    def of(self, sample: str, member: Optional[Member]) -> PeakValue:
        if member is None:
            return PeakValue()
        return self.peaks.get(sample, {}).get(member.sample_peak_id, PeakValue())

    def tolerance(self, sample: str) -> EnvelopeTolerance:
        return self.tolerances.get(sample, DEFAULT_TOLERANCE)


def _positive(member: Optional[Member]) -> bool:
    return member is not None and member.intensity is not None and member.intensity > 0


def carbon_reading(plan: ParentPlan, values: _Values) -> Optional[CarbonReading]:
    """Rule C's raw reading of a parent, on an Orbitrap."""
    if plan.klass != CLASS_ORBITRAP:
        return None
    parent_id = plan.trace.anchor.batch_peak_id
    spectra = []
    for sample, member in sorted(plan.trace.members.items()):
        if not _positive(member):
            continue
        line = plan.c13.members.get(sample) if plan.c13 is not None else None
        own, there = values.of(sample, member), values.of(sample, line)
        spectra.append(
            CarbonSpectrum(
                height=member.intensity,
                line_height=line.intensity if line is not None else None,
                area=own.area,
                line_area=there.area if line is not None else None,
                snr=own.snr,
                occupied=_occupied(line, plan.c13, parent_id),
            )
        )
    anchor = plan.trace.anchor
    return read_carbon_count(
        spectra,
        anchor.consensus_ion_formula,
        plan.trace.centre,
        anchor.consensus_formula,
    )


def _nearby(
    blend: Optional[tuple[float, list[Trace]]], sample: str, target: float
) -> tuple[Optional[float], tuple[tuple[float, float], ...]]:
    """A line's FWHM and the peaks near it in one sample, for its blend
    guard: each one's distance from ``target`` and its height."""
    if blend is None:
        return None, ()
    fwhm, near = blend
    return fwhm, tuple(
        (m.mz - target, m.intensity)
        for t in near
        if (m := t.members.get(sample)) is not None and _positive(m)
    )


def _line_spectra(
    plan: ParentPlan,
    line: Optional[Trace],
    values: _Values,
    predicted: Optional[DiagnosticIsotopologue] = None,
) -> list[LineSpectrum]:
    blend = plan.blends.get(predicted.label) if predicted is not None else None
    out = []
    for sample, member in sorted(plan.trace.members.items()):
        if not _positive(member):
            continue
        found = line.members.get(sample) if line is not None else None
        offset = predicted.mz_offset if predicted is not None else 0.0
        fwhm, nearby = _nearby(blend, sample, member.mz + offset)
        out.append(
            LineSpectrum(
                parent=member.intensity,
                parent_snr=values.of(sample, member).snr,
                line=found.intensity if found is not None else None,
                tolerance=values.tolerance(sample),
                fwhm=fwhm,
                nearby=nearby,
            )
        )
    return out


def _with_id(fact: dict, line: Optional[Trace]) -> dict:
    return {**fact, "batch_peak_id": line.anchor.batch_peak_id if line else None}


def required_fact(
    plan: ParentPlan, values: _Values, efficiency: dict[str, tuple[float, int]]
) -> Optional[dict]:
    """REQ's reading of a parent's required lines; None where it has none."""
    if not plan.required:
        return None
    lines = []
    for line, trace in plan.required:
        element = SIGNATURE_ELEMENT[line.label]
        read = read_required_line(
            line,
            _line_spectra(plan, trace, values, line),
            efficiency.get(element, (1.0, 0))[0],
            plan.klass,
        )
        lines.append((read, trace))
    verdict = required_verdict([read for read, _ in lines])
    return {
        "verdict": verdict,
        "veto": verdict == REQ_ABSENT,
        "lines": [_with_id(read.to_json(), trace) for read, trace in lines],
    }


def high_fact(plan: ParentPlan, values: _Values) -> Optional[dict]:
    """HIGH's reading of a parent's heavy spacings."""
    anchor = plan.trace.anchor
    counts = ion_counts(anchor.consensus_ion_formula)
    expected = expected_m2(counts)
    sign = -1.0 if (ion_charge(anchor.consensus_ion_formula) or 1) < 0 else 1.0
    read = []
    for label, line in plan.high.items():
        spectra = []
        for sample, member in sorted(plan.trace.members.items()):
            if not _positive(member):
                continue
            found = line.members.get(sample) if line is not None else None
            spectra.append(
                HighSpectrum(
                    parent=member.intensity,
                    parent_mz=member.mz,
                    parent_area=values.of(sample, member).area,
                    line=found.intensity if found is not None else None,
                    line_mz=found.mz if found is not None else None,
                    line_area=values.of(sample, found).area,
                    occupied=_occupied(found, line, anchor.batch_peak_id),
                )
            )
        high = read_high_line(
            label, spectra, expected, counts, klass=plan.klass, sign=sign
        )
        read.append((high, line))
    verdict, named = high_verdict([high for high, _ in read])
    if named is None:
        return None
    trace = dict((high.label, line) for high, line in read)[named.label]
    return {
        "verdict": verdict,
        "veto": verdict == HIGH_TOO_HIGH,
        "expected": round(expected, 6),
        "line": _with_id(named.to_json(), trace),
    }


def _h15(plan: LabelPlan, sample: str) -> Optional[float]:
    partner = plan.partner.members.get(sample) if plan.partner else None
    return partner.intensity if _positive(partner) else None


def shadow_reading(plan: LabelPlan) -> Optional[ShadowReading]:
    """The shadow test of a 14N line, where the ion above it is committed."""
    if plan.shadow is None:
        return None
    shadowed, c13 = plan.shadow
    spectra = []
    for sample, member in sorted(plan.trace.members.items()):
        if not _positive(member):
            continue
        h12 = shadowed.members.get(sample)
        h13 = c13.members.get(sample) if c13 is not None else None
        spectra.append(
            (
                member.intensity,
                h13.intensity if _positive(h13) else None,
                h12.intensity if _positive(h12) else None,
                _h15(plan, sample),
            )
        )
    return read_shadow(
        spectra, ion_counts(shadowed.anchor.consensus_ion_formula).get("C", 0)
    )


def _intensity(trace: Optional[Trace], sample: str) -> Optional[float]:
    member = trace.members.get(sample) if trace is not None else None
    return member.intensity if _positive(member) else None


def plan_cluster_ratio(
    plan: LabelPlan, judged: dict[str, Optional[int]], shadows: set[str]
) -> tuple[dict[str, float], int]:
    """The cluster ratio a 14N line is read against, per sample, and the
    references it was read over: the partition's candidates whose impurity
    twin the batch could tell (``judged``, from 4.2g's twin read), but the
    pair under test and a reference whose 14N line is a shadow."""
    found = []
    for labelled, line in plan.references:
        if line is None or line.anchor.batch_peak_id in shadows | {
            plan.trace.anchor.batch_peak_id
        }:
            continue
        samples = set(labelled.members) | set(line.members)
        ratios = reference_ratios(
            {s: (_intensity(line, s), _intensity(labelled, s)) for s in samples},
            judged.get(labelled.anchor.batch_peak_id),
        )
        if ratios is not None:
            found.append(ratios)
    return cluster_ratio(found), len(found)


def label_fact(
    plan: LabelPlan,
    k: dict[str, float],
    n_references: int,
    shadow: Optional[ShadowReading] = None,
) -> dict:
    """The label's reading of a 14N line against the batch's cluster ratio
    ``k`` (:func:`plan_cluster_ratio`)."""
    shadowed = plan.shadow[0] if plan.shadow is not None else None
    pairs = [
        (member.intensity, _h15(plan, sample), k.get(sample))
        for sample, member in sorted(plan.trace.members.items())
        if _positive(member)
    ]
    line = read_label_line(pairs, shadow)
    return {
        **line.to_json(),
        "n_references": n_references,
        "partner_batch_peak_id": (
            plan.partner.anchor.batch_peak_id if plan.partner else None
        ),
        "shadow_batch_peak_id": (
            shadowed.anchor.batch_peak_id if shadowed is not None else None
        ),
    }


def _efficiency(plan: VetoPlan, values: _Values) -> dict[str, tuple[float, int]]:
    """How tall the batch shows each element's required lines."""
    return line_efficiency(
        [
            (SIGNATURE_ELEMENT[line.label], line.ratio, _line_spectra(p, trace, values))
            for p in plan.parents
            for line, trace in p.required
        ]
    )


def read_vetoes(
    plan: VetoPlan,
    peaks: dict[str, dict[str, PeakValue]],
    tolerances: dict[str, EnvelopeTolerance],
    twin_facts: dict[str, dict],
    anchors_by_id: dict[str, Any],
) -> tuple[dict[str, dict], dict]:
    """Read every planned veto, and gather each batch peak's.

    :param plan: :func:`plan_vetoes`.
    :param peaks: :func:`read_peak_values`.
    :param tolerances: Sample -> the envelope tolerance its run fitted.
    :param twin_facts: Anchor id -> its label twin fact (``batch_checks``).
    :param anchors_by_id: Every anchor of the batch, for the handed vetoes.
    :return: Anchor id -> its vetoes, and the batch's tally.
    """
    values = _Values(peaks, tolerances)
    counts = {key: 0 for key in _COUNTS}
    records: dict[str, dict] = defaultdict(dict)
    readings = {
        p.trace.anchor.batch_peak_id: (p, carbon_reading(p, values))
        for p in plan.parents
    }
    # The reference leaves the readings at the scan's edge out of the bias.
    bias = carbon_bias(
        [r for p, r in readings.values() if r is not None and not p.scan_edge]
    )
    efficiency = _efficiency(plan, values)
    for anchor_id, (parent, reading) in readings.items():
        record = records[anchor_id]
        if reading is not None:
            count = judge_carbon_count(
                reading, bias, scan_edge=parent.scan_edge, exempt=parent.exempt
            )
            record[CARBON_COUNT] = _with_id(count.to_json(), parent.c13)
            counts["carbon_read"] += 1
            counts["carbon_agree"] += count.verdict == "agree"
            counts["carbon_contradict"] += count.veto
            counts["carbon_fact"] += count.fact
        required = required_fact(parent, values, efficiency)
        if required is not None:
            record[REQUIRED_LINE] = required
            counts["required_read"] += 1
            counts["required_absent"] += required["veto"]
        high = high_fact(parent, values)
        if high is not None:
            record[LINE_TOO_HIGH] = high
            counts["high_read"] += 1
            counts["high_too_high"] += high["veto"]
    _read_labels(plan, twin_facts, records, counts)
    for anchor_id, twin in twin_facts.items():
        if isinstance(twin, dict) and twin.get("verdict") == "absent":
            records[anchor_id][LABEL_VETO] = [
                {"state": LABEL_NO_TWIN, "record": f"batch_checks.{LABEL_TWIN}"}
            ]
            counts["no_twin"] += 1
    for anchor_id, anchor in anchors_by_id.items():
        handed = handed_vetoes(anchor, anchors_by_id)
        if handed:
            records[anchor_id][ISO_VETO] = handed
            counts["sat"] += sum(v["check"] == CHECK_SAT for v in handed)
            counts["wd"] += sum(v["check"] == CHECK_WD for v in handed)
    return {k: with_veto_lists(v) for k, v in records.items() if v}, counts


def _read_labels(
    plan: VetoPlan, twin_facts: dict[str, dict], records: dict, counts: dict
) -> None:
    """Every 14N line's label fact: the shadows first, which leave the
    cluster ratio's references, then each line against that ratio."""
    shadows = {
        label.trace.anchor.batch_peak_id: shadow_reading(label) for label in plan.labels
    }
    gone = {
        key for key, shadow in shadows.items() if shadow is not None and shadow.holds
    }
    judged = {
        key: twin.get("judged")
        for key, twin in twin_facts.items()
        if isinstance(twin, dict)
    }
    for label in plan.labels:
        key = label.trace.anchor.batch_peak_id
        k, n_references = plan_cluster_ratio(label, judged, gone)
        fact = label_fact(label, k, n_references, shadows[key])
        records[key][LABEL_LINE] = fact
        counts["label_lines"] += 1
        counts["label_refuted"] += fact["refuted"]
        counts["alien"] += fact["alien"]


def with_veto_lists(record: dict) -> dict:
    """A batch peak's vetoes with the lists of what vetoes it, under the
    contract's names: ``iso_veto`` adds the checks read here that refute it
    to the handed ones, ``label_veto`` its 14N line's refutation."""
    iso = [
        {"check": check, "record": CHECK_RECORDS[check]}
        for check, key in (
            (CHECK_C, CARBON_COUNT),
            (CHECK_REQ, REQUIRED_LINE),
            (CHECK_HIGH, LINE_TOO_HIGH),
        )
        if (record.get(key) or {}).get("veto")
    ]
    out = dict(record)
    if iso or record.get(ISO_VETO):
        out[ISO_VETO] = [*iso, *(record.get(ISO_VETO) or [])]
    line = record.get(LABEL_LINE)
    if line and line.get("refuted"):
        out[LABEL_VETO] = [
            {"state": line["state"], "record": LABEL_LINE},
            *(record.get(LABEL_VETO) or []),
        ]
    return out


#: Where a fact names another batch peak, the keys it names it under.
_NAMED = ("batch_peak_id", "partner_batch_peak_id", "shadow_batch_peak_id")


def _names(fact: dict) -> list:
    """The batch peaks a fact names: at its top, and HIGH's under ``line``."""
    names = [fact.get(name) for name in _NAMED]
    line = fact.get("line")
    if isinstance(line, dict):
        names.append(line.get("batch_peak_id"))
    return names


def still_named(vetoes: Optional[dict], by_id: dict[str, Any]) -> Optional[dict]:
    """A batch peak's vetoes as the ledger stands at the write: a fact
    naming a batch peak that went is left out, with the vetoes it gave.
    None where nothing is left."""
    if not isinstance(vetoes, dict):
        return None
    kept = {}
    for key in (CARBON_COUNT, LINE_TOO_HIGH, LABEL_LINE):
        fact = vetoes.get(key)
        if isinstance(fact, dict) and all(
            not named or named in by_id for named in _names(fact)
        ):
            kept[key] = fact
    required = vetoes.get(REQUIRED_LINE)
    if isinstance(required, dict) and all(
        not line.get("batch_peak_id") or line["batch_peak_id"] in by_id
        for line in required.get("lines") or []
    ):
        kept[REQUIRED_LINE] = required
    for key in (ISO_VETO, LABEL_VETO):
        handed = [
            v
            for v in vetoes.get(key) or []
            if v.get("record") not in (CARBON_COUNT, REQUIRED_LINE, LINE_TOO_HIGH)
            and v.get("record") != LABEL_LINE
        ]
        if handed:
            kept[key] = handed
    return with_veto_lists(kept) if kept else None


def standing_vetoes(anchor: Any) -> Optional[dict]:
    """The vetoes an anchor's batch checks record carries, where it was read
    for the anchor's reading; None otherwise. What the level reads.

    A handed veto is served only while its record stands
    (:func:`handed_stands`): a stamp withdrawn or made again, or a strip
    released, moves no reading of the anchor's, so the record alone would
    still serve it."""
    record = batch_checks_record_of(anchor)
    if record is None or not batch_checks_record_reads(
        record,
        anchor.consensus_ion_formula,
        anchor.consensus_formula,
        anchor.ionization_mechanism_id,
    ):
        return None
    vetoes = record.get(VETOES_KEY)
    if not isinstance(vetoes, dict):
        return None
    iso = [v for v in vetoes.get(ISO_VETO) or [] if handed_stands(v, anchor)]
    served = {key: value for key, value in vetoes.items() if key != ISO_VETO}
    if iso:
        served[ISO_VETO] = iso
    return served or None


__all__ = [
    "CARBON_COUNT",
    "CHECK_RECORDS",
    "HALOGEN_ELEMENTS",
    "ISO_VETO",
    "LABEL_LINE",
    "LABEL_VETO",
    "LINE_TOO_HIGH",
    "REQUIRED_LINE",
    "LabelPlan",
    "ParentPlan",
    "PeakValue",
    "VetoPlan",
    "cluster_references",
    "handed_stands",
    "handed_vetoes",
    "label_fact",
    "needed_peaks",
    "plan_cluster_ratio",
    "plan_label",
    "plan_parent",
    "plan_vetoes",
    "read_peak_values",
    "read_vetoes",
    "stamped_as",
    "standing_vetoes",
    "still_named",
    "with_veto_lists",
]
