"""The amine gate's inputs and the NH4 admissibility rule's, recorded as facts.

On a uronium run X ``[M+H]+`` and Y = X - NH3 ``[M+NH4]+`` are one ion. The
reference engine's level rules settle which readings stay in the split's
decomposition set by two rules (peaky's contract, §6.5; the fact map of
``docs/dev/assignment_levels.md``, step 2): the amine gate, which decides each
``[M+NH4]+`` reading, and the NH4 admissibility rule, which keeps Y
``[M+NH4]+`` beside a committed ``[M+H]+`` X only where an ion of Y's uronium
parents is in the run. Mascope has neither: the uronium ``[M+NH4]+`` channel
opens on the reagent's probes and needs no partner, the same-ion election takes
it, and ``cross_channel`` records ``ambiguous_nitrogen``. This module records
what the two rules read, with no verdict on either
(``mascope_tools.composition.amine_gate``), for each ``[M+NH4]+`` reading in a
uronium run's grid: each plausible reading of the split record
(``split_facts``) through ``[M+NH4]+``, and the committed one.

- **Per reading**: Si in Y, its carbon and oxygen and its class (weak or
  multifunctional), the amine Y + NH3 and whether it is valence-possible; who
  protects Y (:func:`protections`: a target library's row, a reference list
  that names it, a person's row), each with its channel; and Y's uronium
  parents (Y ``[M+H]+``, Y's urea cluster): each ion, its m/z, whether it is
  in the scan, and the readings the run commits it under. Beside a committed
  ``[M+H]+``, whether Y is ``admissible`` by the rule.
- **On each committed monoisotopic row** of a uronium run that carries its
  split facts, as :data:`peak_facts.AMINE` (:func:`record_amine_facts`), with
  the scan the run's spectrum spans. A run is one sample, with no time series,
  so a row records no tracking.
- **On each batch peak** whose split the level stage records
  (``split_facts.BATCH_SPLIT``), in its level record under :data:`BATCH_AMINE`
  (:func:`record_batch_amine`): the same, over every sample's monoisotopic
  rows and the batch ledger, with the scan the batch's peaks span, and each
  reading's ``tracking``: the batch peak's own trace against each parent's (the
  batch peak within :data:`amine_gate.PARENT_PPM` of the parent's ion), in
  two-hour bins of acquisition time, r over the bins both hold and the count.

The identification level reads them (``level_inputs.amine_calls``).
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select

from mascope_backend.api.new.peak_assignments.peak_facts import (
    AMINE,
    PEAK_FACTS,
    SPLIT,
    provenance_of,
    record_fact,
)
from mascope_backend.api.new.peak_assignments.row_sources import (
    is_target_library_row,
    named_by_a_list,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    REFERENCE_IDENTITIES_COL,
    ROLE_M0,
    SOURCE_MANUAL,
)
from mascope_backend.api.new.peak_assignments.split_facts import BATCH_SPLIT
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMechanism,
    PeakAssignment,
    Sample,
)
from mascope_tools.composition.amine_gate import (
    NH4,
    PARENT_PPM,
    PROTONATED,
    admissible,
    binned_trace,
    ion_index,
    neutral_facts,
    tracking,
    uronium_parents,
)
from mascope_tools.composition.decompositions import (
    TEST_ELEMENT_SPACE,
    is_uronium,
    same_channel,
)
from mascope_tools.composition.profiles import get_reagent_profile
from mascope_tools.composition.utils import formula_identity


#: The key a batch peak's level record holds its amine facts under
#: (:func:`record_batch_amine`).
BATCH_AMINE = "amine_facts"

#: Who protects Y (:func:`protections`): a row of the target library, a row
#: whose neutral a reference list names, a row a person set.
PROTECTED_TARGET_LIBRARY = "target_library"
PROTECTED_REFERENCE_LIST = "reference_list"
PROTECTED_HAND = "hand"


def nh4_readings(split: Mapping | None) -> list[tuple[str, bool]]:
    """``(Y, committed)`` of each ``[M+NH4]+`` reading of a split record: the
    plausible ones, those only the search grid's elements refuse, which the
    level's space may hold (``level_inputs.split_space``), and the committed
    one whatever its plausibility."""
    out = []
    for entry in (split or {}).get("readings") or []:
        if not same_channel(entry.get("mechanism"), NH4) or not entry.get("formula"):
            continue
        committed = bool(entry.get("committed"))
        held = entry.get("plausible") or entry.get("fails") == TEST_ELEMENT_SPACE
        if held or committed:
            out.append((str(entry["formula"]), committed))
    return out


def protections(
    rows: Iterable[dict], notation_by_id: Mapping[str, str]
) -> dict[str, list[dict]]:
    """Who protects each neutral the rows commit: neutral identity -> each
    ``by`` (``PROTECTED_*``) with the ``mechanism`` of the row it is on, each
    once, sorted."""
    found: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for row in rows:
        if row.get("role") != ROLE_M0 or not row.get("assigned_formula"):
            continue
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id"))) or ""
        identity = formula_identity(row["assigned_formula"])
        if is_target_library_row(row):
            found[identity].add((PROTECTED_TARGET_LIBRARY, notation))
        if named_by_a_list(row):
            found[identity].add((PROTECTED_REFERENCE_LIST, notation))
        if row.get("source") == SOURCE_MANUAL:
            found[identity].add((PROTECTED_HAND, notation))
    return {
        identity: [{"by": by, "mechanism": notation} for by, notation in sorted(pairs)]
        for identity, pairs in found.items()
    }


@dataclass
class AmineInputs:
    """What a run's or a batch's readings are read against.

    :ivar ions: The committed readings' ions (``amine_gate.ion_index``).
    :ivar scan: The first and last m/z read; None where none was.
    :ivar protection: Who protects each neutral (:func:`protections`).
    :ivar traces: Batch peak -> its trace in two-hour bins; empty on a run.
    :ivar peaks_by_mz: The batch's peaks, ``(m/z, id)`` sorted; empty on a run.
    """

    ions: dict
    scan: Optional[tuple[float, float]]
    protection: dict[str, list[dict]]
    traces: dict[str, dict[int, float]] = field(default_factory=dict)
    peaks_by_mz: list[tuple[float, str]] = field(default_factory=list)

    def peak_at(self, mz: float) -> Optional[str]:
        """The batch peak nearest an m/z within ``PARENT_PPM``; None where
        none is."""
        at = bisect.bisect_left(self.peaks_by_mz, (mz, ""))
        best: Optional[tuple[float, str]] = None
        for peak_mz, peak_id in self.peaks_by_mz[max(0, at - 1) : at + 1]:
            ppm = abs(peak_mz - mz) / mz * 1e6
            if ppm <= PARENT_PPM and (best is None or ppm < best[0]):
                best = (ppm, peak_id)
        return best[1] if best else None


def scan_of(mzs: Iterable[Optional[float]]) -> Optional[tuple[float, float]]:
    """The first and last of the m/z read; None where none was."""
    values = [float(mz) for mz in mzs if mz is not None]
    return (min(values), max(values)) if values else None


def spectrum_scan(peaks: Any) -> Optional[tuple[float, float]]:
    """A run's scan: the first and last m/z of its spectrum's peaks with a
    height, whatever each is read as (the reference's ``scan_range``).

    :param peaks: The run's peaks (``mz``, ``intensity``); None where it has
        none.
    """
    if peaks is None:
        return None
    return scan_of(peaks.loc[peaks["intensity"] > 0, "mz"].tolist())


def _tracking(peak_id: str, parents: Sequence[dict], inputs: AmineInputs) -> dict:
    """The batch peak's trace against each of Y's parents' (``tracking``),
    each parent naming the batch peak whose trace stands for it."""
    ids = {p["mechanism"]: inputs.peak_at(p["mz"]) for p in parents}
    record = tracking(
        inputs.traces.get(peak_id),
        {
            notation: inputs.traces.get(found) if found else None
            for notation, found in ids.items()
        },
    )
    for entry in record["parents"]:
        entry["batch_peak_id"] = ids.get(entry["mechanism"])
    return record


def amine_record(
    split: Mapping | None,
    inputs: AmineInputs,
    peak_id: Optional[str] = None,
) -> Optional[dict]:
    """The amine facts of one ion, off its split record.

    :param split: The ion's split record (``split_facts``).
    :param inputs: The run's or the batch's (:class:`AmineInputs`).
    :param peak_id: The batch peak, whose trace each reading is tracked by;
        None on a run, which records no tracking.
    :return: ``readings``, one per ``[M+NH4]+`` reading (:func:`nh4_readings`),
        and the ``scan``; None where the split has none.
    """
    readings = []
    beside_protonated = same_channel((split or {}).get("channel"), PROTONATED)
    for formula, committed in nh4_readings(split):
        facts = neutral_facts(formula)
        parents = uronium_parents(formula, inputs.ions, inputs.scan)
        if facts is None or parents is None:
            continue
        entry: dict[str, Any] = {
            "formula": formula,
            **facts,
            "protected": inputs.protection.get(formula_identity(formula), []),
            "parents": parents,
        }
        if committed:
            entry["committed"] = True
        if beside_protonated:
            entry["admissible"] = admissible(parents)
        if peak_id is not None:
            entry["tracking"] = _tracking(peak_id, parents, inputs)
        readings.append(entry)
    if not readings:
        return None
    return {
        "readings": readings,
        "scan": list(inputs.scan) if inputs.scan else None,
    }


def record_amine_facts(
    rows: Iterable[dict],
    *,
    notation_by_id: Mapping[str, str],
    resolved: Any,
    peaks: Any,
) -> int:
    """Record each committed monoisotopic row's amine facts, on a uronium run.

    Read off the row's split facts (``split_facts.record_splits``), so after
    them; a row with none records none.

    :param rows: The run's committed rows and their lines, mutated in place.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param resolved: The run's resolved chemistry (``profiles.ResolvedProfile``).
    :param peaks: The run's spectrum (``mz``, ``intensity``), whose span is the
        scan (:func:`spectrum_scan`): the rows hold only the committed peaks,
        the unassigned, reagent and artifact ones join them later.
    :return: How many rows it recorded.
    """
    if not is_uronium(resolved.profile):
        return 0
    rows = list(rows)
    committed = [
        row
        for row in rows
        if row.get("role") == ROLE_M0 and row.get("assigned_formula")
    ]
    inputs = AmineInputs(
        ions=ion_index(
            (
                row["assigned_formula"],
                notation_by_id.get(str(row.get("ionization_mechanism_id"))),
                row.get("ion_formula"),
            )
            for row in committed
        ),
        scan=spectrum_scan(peaks),
        protection=protections(committed, notation_by_id),
    )
    recorded = 0
    for row in committed:
        facts = provenance_of(row).get(PEAK_FACTS)
        if not isinstance(facts, dict) or not isinstance(facts.get(SPLIT), dict):
            continue
        record = amine_record(facts[SPLIT], inputs)
        record_fact(row, AMINE, record)
        recorded += record is not None
    return recorded


# --- the batch ----------------------------------------------------------------------


def uronium_split(record: Mapping | None) -> Optional[dict]:
    """A batch peak's split record (``split_facts.BATCH_SPLIT``) where its
    space is a uronium run's and it holds an ``[M+NH4]+`` reading; else None."""
    split = (record or {}).get(BATCH_SPLIT)
    if not isinstance(split, dict) or not nh4_readings(split):
        return None
    try:
        profile = get_reagent_profile(str((split.get("space") or {}).get("profile")))
    except (KeyError, ValueError):
        return None
    return split if is_uronium(profile) else None


#: Batch peaks per member read.
_CHUNK = 500


async def _notations(session, mechanism_ids: Iterable[str]) -> dict[str, str]:
    ids = sorted({str(i) for i in mechanism_ids if i})
    if not ids:
        return {}
    return {
        mechanism_id: notation
        for mechanism_id, notation in (
            await session.execute(
                select(
                    IonizationMechanism.ionization_mechanism_id,
                    IonizationMechanism.ionization_mechanism,
                ).where(IonizationMechanism.ionization_mechanism_id.in_(ids))
            )
        ).all()
        if notation
    }


async def _member_rows(session, sample_batch_id: str) -> list[dict]:
    """Every monoisotopic row the batch's peaks hold, with what
    :func:`protections` and the ion index read."""
    rows = (
        await session.execute(
            select(
                PeakAssignment.assigned_formula,
                PeakAssignment.ion_formula,
                PeakAssignment.ionization_mechanism_id,
                PeakAssignment.source,
                PeakAssignment.target_compound_id,
                PeakAssignment.provenance[REFERENCE_IDENTITIES_COL].label("names"),
            )
            .join(
                BatchPeakOccurrence,
                BatchPeakOccurrence.peak_assignment_id
                == PeakAssignment.peak_assignment_id,
            )
            .join(
                BatchPeak, BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id
            )
            .where(
                BatchPeak.sample_batch_id == sample_batch_id,
                PeakAssignment.role == ROLE_M0,
                PeakAssignment.assigned_formula.is_not(None),
            )
        )
    ).all()
    return [
        {
            "role": ROLE_M0,
            "assigned_formula": row.assigned_formula,
            "ion_formula": row.ion_formula,
            "ionization_mechanism_id": row.ionization_mechanism_id,
            "source": row.source,
            "target_compound_id": row.target_compound_id,
            "provenance": {REFERENCE_IDENTITIES_COL: row.names},
        }
        for row in rows
    ]


async def _traces(
    session, sample_batch_id: str, peak_ids: Iterable[str]
) -> dict[str, dict[int, float]]:
    """These batch peaks' traces in two-hour bins of acquisition time."""
    times: dict[str, datetime] = {
        sample: when
        for sample, when in (
            await session.execute(
                select(Sample.sample_item_id, Sample.datetime_utc).where(
                    Sample.sample_batch_id == sample_batch_id,
                    Sample.datetime_utc.is_not(None),
                )
            )
        ).all()
    }
    heights: dict[str, dict[str, float]] = defaultdict(dict)
    ids = sorted(set(peak_ids))
    for start in range(0, len(ids), _CHUNK):
        for peak_id, sample, intensity in (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_item_id,
                    BatchPeakOccurrence.intensity,
                ).where(
                    BatchPeakOccurrence.batch_peak_id.in_(ids[start : start + _CHUNK])
                )
            )
        ).all():
            heights[peak_id][sample] = intensity
    return {
        peak_id: binned_trace(by_sample, times)
        for peak_id, by_sample in heights.items()
    }


async def batch_inputs(
    session, sample_batch_id: str, anchors: Sequence[Any], splits: Mapping[str, dict]
) -> AmineInputs:
    """What the batch's readings are read against (:class:`AmineInputs`): its
    ledger's and every sample's monoisotopic readings, its peaks' m/z, and
    the traces of the peaks ``splits`` names and their readings' parents."""
    rows = await _member_rows(session, sample_batch_id)
    notation_by_id = await _notations(
        session,
        [row["ionization_mechanism_id"] for row in rows]
        + [anchor.ionization_mechanism_id for anchor in anchors],
    )
    ledger = [
        (
            anchor.consensus_formula,
            notation_by_id.get(str(anchor.ionization_mechanism_id)),
            anchor.consensus_ion_formula,
        )
        for anchor in anchors
        if anchor.consensus_formula and not anchor.consensus_role
    ]
    inputs = AmineInputs(
        ions=ion_index(
            [
                *(
                    (
                        row["assigned_formula"],
                        notation_by_id.get(str(row["ionization_mechanism_id"])),
                        row["ion_formula"],
                    )
                    for row in rows
                ),
                *ledger,
            ]
        ),
        scan=scan_of(anchor.mz for anchor in anchors),
        protection=protections(rows, notation_by_id),
        peaks_by_mz=sorted(
            (float(anchor.mz), anchor.batch_peak_id)
            for anchor in anchors
            if anchor.mz is not None
        ),
    )
    wanted = set(splits)
    for split in splits.values():
        for formula, _committed in nh4_readings(split):
            for parent in uronium_parents(formula, {}, None) or []:
                found = inputs.peak_at(parent["mz"])
                if found:
                    wanted.add(found)
    inputs.traces = await _traces(session, sample_batch_id, wanted)
    return inputs


async def record_batch_amine(
    session, sample_batch_id: str, anchors: Sequence[Any], records: dict[str, dict]
) -> int:
    """Record each uronium batch peak's amine facts in its level record
    (:data:`BATCH_AMINE`), off the split the record holds.

    :param records: Batch peak -> its level record, mutated in place.
    :return: How many records it recorded in.
    """
    splits = {
        peak_id: split
        for peak_id, record in records.items()
        if (split := uronium_split(record)) is not None
    }
    if not splits:
        return 0
    inputs = await batch_inputs(session, sample_batch_id, anchors, splits)
    recorded = 0
    for peak_id, split in splits.items():
        record = amine_record(split, inputs, peak_id)
        if record is not None:
            records[peak_id][BATCH_AMINE] = record
            recorded += 1
    return recorded


__all__ = [
    "BATCH_AMINE",
    "PROTECTED_HAND",
    "PROTECTED_REFERENCE_LIST",
    "PROTECTED_TARGET_LIBRARY",
    "AmineInputs",
    "amine_record",
    "batch_inputs",
    "nh4_readings",
    "protections",
    "record_amine_facts",
    "record_batch_amine",
    "scan_of",
    "spectrum_scan",
    "uronium_split",
]
