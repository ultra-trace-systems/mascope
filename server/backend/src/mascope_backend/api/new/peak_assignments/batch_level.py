"""The batch's identification level: each batch peak's reading, one pooled pair.

A sample's run levels each committed row one file alone
(``identification_level``). A batch levels each batch peak that reads a
formula as one pooled pair of its source (peaky's contract §10.2, decision
40): its members' samples pooled, every file-count minimum 3 (1 where its
ionization mode's batch peaks span one sample), with the facts only a batch
records: the batch's vetoes (rules C, REQ, HIGH, SAT, WD and the label
twin's, ``batch_vetoes``), the route fact (``route_facts``), the series line
test and rule C's 13C reading on an Orbitrap (``series_line_facts``,
``batch_vetoes``), the TOF test set (``tof_facts``), the amine gate's
tracking (``amine_facts``), and the series exclusion over the batch's CH2
and CF2 chains (``series_facts``). The rules are ``level_rules``', the same
ones a sample's row reads; this module reads the batch's records into them.

**The order** (a stage of the pass, the last, ``batch_stages``): the
calibrated windows with each batch peak's competitors and chains and the TOF
test set are recorded first (``batch_window``, ``tof_facts``); then, here,
each batch peak's facts pooled over its members (the lowconf and fluorine
pair facts, the split over the batch's grid, the line tests over its samples,
the series line test, the amine facts), then the levels, iterated with the
series exclusion's anchors to a fixed point (``level_rules.decide_source``),
then the urea cluster-partner rule over the converged levels
(``level_rules.with_partner``).

**What the pair reads of its members.** A setter of implausible chemistry
asked of any member (the mass gate's z past 6 of any of them, a ladder any
refutes); the plausibility, the structures and the name universe of the
formula, which every member shares; a list naming it on any member; each
sample's evidence against the lowconf bar, asked again of the members and
never taken from a stored fact, which names the bar it was made at. The other
pooled facts are the facts modules' own (``pair_facts``).

**Its split's space** is its own ionization mode's level space, the one its
competitors are counted in (``level_inputs.split_space``), with the halogen
its own lines open over the batch's files; on a TOF the HNO3 twins' readings
join the decompositions (``tof_facts``).

The record names the reading it was read for and stands while the consensus
names it (``standing_batch_level_record``). Nothing moves: no tier, role,
member or per-sample run.
"""

from __future__ import annotations

import asyncio
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from sqlalchemy import select

from mascope_backend.api.lib.api_features import api_controller_background_task
from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.amine_facts import (
    BATCH_AMINE,
    record_batch_amine,
)
from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    BATCH_LEVEL_KEY,
    batch_checks_record_reads,
    is_monoisotopic,
    is_stale,
)
from mascope_backend.api.new.peak_assignments.batch_runs import touch_ledger
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    standing_route_fact_record,
    tof_test_set_record_of,
)
from mascope_backend.api.new.peak_assignments.batch_vetoes import standing_vetoes
from mascope_backend.api.new.peak_assignments.calibrated_window import (
    standing_calibrated_window_record,
)
from mascope_backend.api.new.peak_assignments.fluorine_facts import (
    PAIR_FACTS,
    lowconf_fact,
    pair_facts,
)
from mascope_backend.api.new.peak_assignments.identification_level import (
    IDENTIFICATION_LEVEL,
    LEVELS,
    engine_stated,
    level_record,
    members_level,
)
from mascope_backend.api.new.peak_assignments.isotope_line_facts import (
    ISOTOPE_LINES,
    batch_line_tests,
)
from mascope_backend.api.new.peak_assignments.isotope_line_facts import (
    Member as LineMember,
)
from mascope_backend.api.new.peak_assignments.level_competitors import (
    batch_spaces,
    pooled_own_line_open,
)
from mascope_backend.api.new.peak_assignments.level_inputs import (
    ACID_CLUSTERS,
    amine_calls,
    own_line_note,
    split_readings,
    split_space,
    universe_of,
)
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    RULES_VERSION,
    UREA_CLUSTER,
    Competitor,
    Level,
    Options,
    PairFacts,
    PartnerFacts,
    Veto,
    decide_source,
    with_partner,
)
from mascope_backend.api.new.peak_assignments.peak_facts import PEAK_FACTS
from mascope_backend.api.new.peak_assignments.peak_facts import SPLIT as SPLIT_FACT
from mascope_backend.api.new.peak_assignments.series_line_facts import (
    SERIES_LINES,
    batch_series_lines,
)
from mascope_backend.api.new.peak_assignments.split_facts import (
    BATCH_SPLIT,
    batch_grid,
    batch_split,
)
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    PeakAssignment,
    async_session,
)
from mascope_tools.composition.decompositions import is_ion_only, same_channel
from mascope_tools.composition.level_space import LevelSpace
from mascope_tools.composition.route_fact import common_trend_residuals, route_r
from mascope_tools.composition.utils import parse_composition


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


# --- the record -------------------------------------------------------------------


def batch_level_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The batch level record an anchor carries under
    ``provenance.identification_level``, or None. A record names a level, or
    says why it states none (``level`` None with its ``evidence``); a stale
    one is left out unless asked for (``batch_peaks.kept_record``)."""
    provenance = getattr(anchor, "provenance", None)
    record = provenance.get(BATCH_LEVEL_KEY) if isinstance(provenance, dict) else None
    if isinstance(record, dict) and (record.get("level") or "evidence" in record):
        return record if stale or not is_stale(record) else None
    return None


def standing_batch_level_record(anchor: Any) -> Optional[dict]:
    """The batch level record an anchor carries, where it was read for the
    anchor's consensus reading - its ion, formula and mechanism, as a batch
    checks record is; None otherwise. What the ledger, the export and a
    sample's row serve; the consensus keeps it while it names that reading
    (``batch_peaks.compute_consensus``)."""
    record = batch_level_record_of(anchor)
    if record is None or not batch_checks_record_reads(
        record,
        getattr(anchor, "consensus_ion_formula", None),
        getattr(anchor, "consensus_formula", None),
        getattr(anchor, "ionization_mechanism_id", None),
    ):
        return None
    return record


def level_columns(record: Optional[dict]) -> dict:
    """What the batch ledger serves of a batch peak's own level: ``level``,
    ``level_evidence`` and ``level_lift``, as a run's row carries them, and
    the record as ``identification_level``; each None where no level of the
    batch stands for the consensus reading
    (:func:`standing_batch_level_record`). The ledger's ``member_level`` and
    ``member_levels`` stay beside them: the members' split.

    The record's ``pair_facts`` stays stored and is not served: its lowconf
    fact lists every member's sample, which on every row would weigh down a
    ledger kept metadata-only so that a 1000+ row one stays cheap. Its reader,
    the level, takes it from the stored record."""
    if not isinstance(record, dict) or not scale.is_stated(record.get("level")):
        return {
            "level": None,
            "level_evidence": None,
            "level_lift": None,
            "identification_level": None,
        }
    return {
        "level": record["level"],
        "level_evidence": record.get("evidence"),
        "level_lift": record.get("lift"),
        "identification_level": {
            key: value for key, value in record.items() if key != PAIR_FACTS
        },
    }


def batch_level_fields(anchor: Any) -> dict:
    """The batch export's columns of an anchor's own level: ``batch_level``,
    ``batch_level_evidence`` and ``batch_level_lift``, and the contract's
    columns ``batch_ion_only_why``, ``batch_fact_kind`` and
    ``batch_fact_family``."""
    record = standing_batch_level_record(anchor) or {}
    return {
        "batch_level": record.get("level"),
        "batch_level_evidence": record.get("evidence"),
        "batch_level_lift": record.get("lift"),
        "batch_ion_only_why": record.get("ion_only_why") or None,
        "batch_fact_kind": record.get("fact_kind") or None,
        "batch_fact_family": record.get("fact_family") or None,
    }


def row_batch_level(row: dict, anchor: Any) -> Optional[dict]:
    """The batch's level on a sample's row, beside the row's own: the level
    its batch peak's pooled pair reads, where the row commits that reading
    and the two differ. Marked ``borrowed`` and naming the batch peak, as a
    batch-level verdict that reaches a sample is; the row's own level is the
    one of its one file alone (§10.1, §10.2). None where the row reads
    another formula, no level of the batch stands, or the two agree."""
    if anchor is None or row.get("role") != "M0":
        return None
    record = standing_batch_level_record(anchor)
    if record is None or record.get("formula") != row.get("assigned_formula"):
        return None
    if not scale.is_stated(record.get("level")) or record["level"] == row.get("level"):
        return None
    return {
        "level": record["level"],
        "evidence": record.get("evidence"),
        "lift": record.get("lift"),
        "borrowed": True,
        "batch_peak_id": anchor.batch_peak_id,
        "batch_level": record["level"],
    }


# --- the members ------------------------------------------------------------------


@dataclass(frozen=True)
class MemberLevel:
    """What a member's run recorded of the consensus formula.

    :ivar level: The run row's ``level`` column.
    :ivar record: Its ``provenance.identification_level``, where it carries
        one.
    :ivar ion_formula: The run row's ion.
    :ivar intensity: The member's height.
    :ivar split: Its run row's split facts (``peak_facts.SPLIT``), where it
        carries them.
    :ivar facts: The row's facts record (``peak_facts``), where it carries one.
    :ivar evidence: The row's evidence, fit x plausibility.
    :ivar plausibility: The row's stored plausibility.
    :ivar mass_z: The row's mass z at its run's model.
    :ivar named: Whether a reference list names the row's neutral.
    """

    sample_item_id: str
    level: Optional[str]
    record: Optional[dict]
    ion_formula: Optional[str]
    intensity: Optional[float] = None
    split: Optional[dict] = None
    facts: Optional[dict] = None
    evidence: Optional[float] = None
    plausibility: Optional[float] = None
    mass_z: Optional[float] = None
    named: bool = False


def reads_a_formula(anchor: Any) -> bool:
    """Whether an anchor's reading commits a formula a level is stated of: a
    monoisotopic reading of a formula that no source role accounts for."""
    return (
        is_monoisotopic(anchor)
        and bool(anchor.consensus_formula)
        and not anchor.consensus_role
    )


#: Anchors per member read: one row per (anchor, sample), each with its
#: records, so the read is bounded however large the batch.
_CHUNK = 500


async def _members(session, anchors: Sequence[Any]) -> dict[str, list[MemberLevel]]:
    """Each anchor's members whose run committed its consensus formula, with
    what their row recorded: one statement per chunk of anchors, the records
    read out of the provenance alone."""
    found: dict[str, list[MemberLevel]] = defaultdict(list)
    ids = sorted(anchor.batch_peak_id for anchor in anchors)
    provenance = PeakAssignment.provenance
    for start in range(0, len(ids), _CHUNK):
        rows = (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_item_id,
                    BatchPeakOccurrence.intensity,
                    PeakAssignment.level,
                    PeakAssignment.ion_formula,
                    provenance[IDENTIFICATION_LEVEL].label("record"),
                    provenance[PEAK_FACTS][SPLIT_FACT].label("split"),
                    provenance[PEAK_FACTS].label("facts"),
                    provenance["evidence"].as_float().label("evidence"),
                    provenance["plausibility"].as_float().label("plausibility"),
                    provenance["mass_z"].as_float().label("mass_z"),
                    provenance["reference_identities"].label("identities"),
                )
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .join(
                    PeakAssignment,
                    PeakAssignment.peak_assignment_id
                    == BatchPeakOccurrence.peak_assignment_id,
                )
                .where(
                    BatchPeak.batch_peak_id.in_(ids[start : start + _CHUNK]),
                    PeakAssignment.assigned_formula == BatchPeak.consensus_formula,
                )
            )
        ).all()
        for row in rows:
            found[row.batch_peak_id].append(
                MemberLevel(
                    sample_item_id=row.sample_item_id,
                    level=row.level,
                    record=row.record if isinstance(row.record, dict) else None,
                    ion_formula=row.ion_formula,
                    intensity=row.intensity,
                    split=row.split if isinstance(row.split, dict) else None,
                    facts=row.facts if isinstance(row.facts, dict) else None,
                    evidence=row.evidence,
                    plausibility=row.plausibility,
                    mass_z=row.mass_z,
                    named=isinstance(row.identities, list) and bool(row.identities),
                )
            )
    return found


def _by_sample(members: Sequence[MemberLevel]) -> dict[str, MemberLevel]:
    """Each sample's member, the one with the most evidence standing for it."""
    best: dict[str, MemberLevel] = {}
    for member in members:
        held = best.get(member.sample_item_id)
        if held is None or (member.evidence or 0.0) > (held.evidence or 0.0):
            best[member.sample_item_id] = member
    return best


def pooled_facts(members: Sequence[MemberLevel]) -> Optional[dict]:
    """The facts of a batch peak's reading pooled over its members
    (``fluorine_facts.pair_facts``), a sample's best member standing for it."""
    return pair_facts(
        {
            sample: {"facts": member.facts, "evidence": member.evidence}
            for sample, member in _by_sample(members).items()
        }
    )


def _lowconf(members: Sequence[MemberLevel]) -> bool:
    """Whether every sample's evidence is under the bar of this build."""
    fact = lowconf_fact({s: m.evidence for s, m in _by_sample(members).items()})
    return bool((fact or {}).get("every_sample_under"))


def fact_records(
    anchors: Sequence[Any],
    members: Mapping[str, Sequence[MemberLevel]],
    *,
    batch_peak_run_id: Optional[str] = None,
) -> dict[str, dict]:
    """Each batch peak's record, before its level: the reading it is read
    for, its pair facts pooled over its members and its split over the
    batch's grid. The line tests, the series line test and the amine facts
    join it next (:func:`run_batch_levels`)."""
    channels = batch_grid(member.split for held in members.values() for member in held)
    records: dict[str, dict] = {}
    for anchor in anchors:
        if not reads_a_formula(anchor):
            continue
        held = list(members.get(anchor.batch_peak_id, []))
        if not held:
            continue
        record = {
            "formula": anchor.consensus_formula,
            "ion_formula": anchor.consensus_ion_formula,
            "ionization_mechanism_id": anchor.ionization_mechanism_id,
            "batch_peak_run_id": batch_peak_run_id,
            PAIR_FACTS: pooled_facts(held) or {},
        }
        split = batch_split(
            anchor.consensus_ion_formula,
            anchor.consensus_formula,
            [member.split for member in held],
            channels,
        )
        if split is not None:
            record[BATCH_SPLIT] = split
        records[anchor.batch_peak_id] = record
    return records


def _member_levels(members: Iterable[MemberLevel]) -> list[tuple[str, int]]:
    """The members' own run levels, counted, in the scale's order."""
    counts = Counter(m.level for m in members if scale.is_stated(m.level))
    order = (*LEVELS, *scale.BUCKETS)
    return [(level, counts[level]) for level in order if counts[level]]


async def record_line_tests(
    anchors: Sequence[Any],
    members: Mapping[str, Sequence[MemberLevel]],
    records: dict[str, dict],
) -> dict:
    """Each batch peak's line tests over its members' samples
    (``isotope_line_facts.batch_line_tests``), recorded in its pair facts;
    off the loop, as the tests predict every competitor's lines.

    :return: The run's record of them.
    """
    found, summary = await asyncio.to_thread(
        batch_line_tests,
        [anchor for anchor in anchors if anchor.batch_peak_id in records],
        {
            anchor_id: [
                LineMember(
                    member.sample_item_id,
                    member.intensity,
                    (member.facts or {}).get(ISOTOPE_LINES),
                )
                for member in held
            ]
            for anchor_id, held in members.items()
        },
    )
    for anchor_id, fact in found.items():
        records[anchor_id].setdefault(PAIR_FACTS, {})[ISOTOPE_LINES] = fact
    return summary


async def record_series_lines(
    sample_batch_id: str,
    anchors: Sequence[Any],
    records: dict[str, dict],
    line_tests: Optional[dict],
) -> dict:
    """Each batch peak's isotope lines read along the batch's series
    (``series_line_facts.batch_series_lines``), recorded in its pair facts.

    :return: The run's record of them: each mode's bands.
    """
    found, summary = await batch_series_lines(sample_batch_id, anchors, line_tests)
    for anchor_id, fact in found.items():
        record = records.get(anchor_id)
        if record is not None:
            record.setdefault(PAIR_FACTS, {})[SERIES_LINES] = fact
    return summary


# --- the batch's context ----------------------------------------------------------


@dataclass(frozen=True)
class BatchContext:
    """What every pair of a batch reads beside its own records.

    :ivar instrument: The batch's instrument class record (``tof_facts``):
        ``class``, ``assessed`` and why not.
    :ivar no_window_modes: The ionization modes with no run window: no sample
        of the mode calibrated alone and its pooled core fell short. The
        windows are stated per mode (``batch_window``, MAS-1736), so a batch
        peak reads its own mode's.
    :ivar spaces: Each ionization mode's level space and its shadow
        (``level_competitors.batch_spaces``), which its batch peaks' splits
        are judged in; a mode none of whose samples recorded one is left out,
        and its batch peaks, with no competitors read, state no level.
    :ivar labelled: Whether the batch reads the labelled nitrate.
    :ivar uronium: Whether its reagent is uronium.
    """

    instrument: Optional[dict] = None
    no_window_modes: frozenset = frozenset()
    spaces: Mapping[Optional[str], tuple[LevelSpace, Optional[LevelSpace]]] = field(
        default_factory=dict
    )
    labelled: bool = False
    uronium: bool = False


def _not_assessed(record: Optional[dict]) -> str:
    """Why a batch is not assessed (§1.2), or empty: an Orbitrap-class batch,
    or a TOF-class batch with a fitted axis, is."""
    if not isinstance(record, dict):
        return "the batch recorded no instrument class"
    if record.get("assessed"):
        return ""
    reason = record.get("reason")
    r200 = record.get("r200")
    words = {
        "class_unrecorded": "no sample's run recorded its instrument class",
        "no_width_model": "no width model: the instrument class is unknown",
        "no_tof_axis": "a TOF batch with no fitted mass axis",
    }
    text = words.get(str(reason), str(reason or "not assessed"))
    if isinstance(r200, (int, float)) and r200:
        text += f" (width model R(200) = {r200:,.0f})"
    return text


def _counts(formula: Optional[str]) -> dict[str, int]:
    if not formula:
        return {}
    try:
        return {
            str(k): int(v)
            for k, v in dict(parse_composition(str(formula))).items()
            if int(v)
        }
    except Exception:  # noqa: BLE001 - a formula nothing reads has no counts
        return {}


def _vetoes(served: Optional[dict]) -> tuple[Veto, ...]:
    """The batch's vetoes of a reading (§3.2), as the level reads them."""
    if not isinstance(served, dict):
        return ()
    found = []
    for entry in served.get("iso_veto") or []:
        if isinstance(entry, dict) and entry.get("check"):
            note = entry.get("label") or entry.get("record") or ""
            found.append(Veto(str(entry["check"]), str(note)))
    for entry in served.get("label_veto") or []:
        if isinstance(entry, dict):
            found.append(Veto("K", str(entry.get("state") or "")))
    return tuple(found)


def _contradicted(tests: dict) -> tuple[tuple[str, str], ...]:
    """The pooled reading's own-line tests that refute it (§5.3)."""
    if not tests.get("contradicted"):
        return ()
    found = []
    for line in tests.get("a") or []:
        if isinstance(line, dict):
            found.append(
                (
                    "a",
                    f"its {line.get('line')} line {line.get('what')} in "
                    f"{line.get('bad')} of {line.get('tested')} testable files",
                )
            )
    for line in tests.get("b") or []:
        if isinstance(line, dict):
            found.append(
                (
                    "b",
                    f"an in-band {line.get('line')} line of {line.get('of')} it "
                    "predicts nothing comparable at",
                )
            )
    c = tests.get("c")
    if isinstance(c, dict) and c.get("verdict") == "contradicts":
        found.append(
            (
                "c",
                f"the observed carbon count {c.get('observed')} against its "
                f"{c.get('carbons')}",
            )
        )
    return tuple(found)


def _competitors(
    window: dict, tests: dict
) -> tuple[tuple[Competitor, ...], dict[str, str]]:
    """The batch peak's competitors (its window record's), each with the
    test that put it out, and their names by ion (for the series test)."""
    record = window.get("competitors") or {}
    excluded = {}
    for entry in tests.get("excluded") or []:
        if isinstance(entry, dict) and entry.get("ion"):
            test = next((t for t in ("a", "b", "c", "k") if entry.get(t)), None)
            if test is not None:
                excluded[str(entry["ion"])] = test
    found: list[Competitor] = []
    names: dict[str, str] = {}
    listed = [e for e in record.get("competitors") or [] if isinstance(e, dict)]
    for entry in listed:
        ion = str(entry.get("ion") or "")
        line = " line of " in ion or "isotope_line" in (entry.get("sources") or [])
        name = _name(entry)
        names[ion] = name
        found.append(
            Competitor(
                name=name,
                ion=None if line else ion,
                excluded_by=None if line else excluded.get(ion),
                series_testable=not line,
            )
        )
    total = int(record.get("competitors_total") or len(listed))
    if total > len(listed):
        found.append(
            Competitor(
                name=f"{total - len(listed)} more in the window, past the "
                f"{len(listed)} the record lists",
                series_testable=False,
            )
        )
    for entry in record.get("not_counted") or []:
        if isinstance(entry, dict):
            found.append(Competitor(name=_name(entry), counted=False))
    return tuple(found), names


def _name(entry: dict) -> str:
    readings = [
        r
        for r in entry.get("readings") or []
        if isinstance(r, dict) and r.get("formula")
    ]
    if readings and " line of " not in str(entry.get("ion") or ""):
        first = readings[0]
        return " ".join(
            str(part) for part in (first["formula"], first.get("mechanism")) if part
        )
    return str(entry.get("ion") or "?")


def _split_of(
    neutral: str, split: dict, pooled: dict, tof_set: dict, ctx: BatchContext, mode: Any
) -> dict:
    """A batch peak's decompositions as its pair reads them (``PairFacts``'
    ``readings``, ``locked`` and ``own_line``), each judged in its ionization
    mode's level space (``level_inputs.split_space``); on a TOF with its HNO3
    twins' readings among them (§1.3)."""
    spaces = ctx.spaces.get(mode)
    space, own_line = None, None
    if spaces is not None:
        space = split_space(neutral, spaces)
        if (ctx.instrument or {}).get("class") == "orbitrap":
            tests = pooled.get(ISOTOPE_LINES) or {}
            series = pooled.get(SERIES_LINES) or {}
            if series.get("read"):
                # It replaces the vote's matched lines (§5.3); which lines
                # could be tested stays the vote's.
                tests = {**tests, "matched": series.get("matched")}
            own_line = pooled_own_line_open(
                neutral,
                space,
                split.get("channel"),
                tests,
                profile=(split.get("space") or {}).get("profile"),
            )
            space = split_space(neutral, spaces, own_line)
    twins = (tof_set.get("twins") or {}).get("readings") or ()
    readings, locked = split_readings(split, space, twins)
    return {"readings": readings, "locked": locked, "own_line": own_line_note(own_line)}


def _lines(
    pair_facts_record: dict, neutral: str, *, tof: bool
) -> tuple[frozenset[str], dict[str, str], Optional[bool]]:
    """The neutral's elements an own in-band line gives the pooled pair
    (§5.3, §8): on an Orbitrap the series line test's, which replaces the
    vote (C from the 13C line alone, with the carbon range it admits); where
    the series was not read, the vote's over the files, C not among them (no
    13C gate can run without the S/N it reads); on a TOF only a 37Cl or
    81Br line is fact-grade (§1.3)."""
    series = pair_facts_record.get(SERIES_LINES) or {}
    tests = pair_facts_record.get(ISOTOPE_LINES) or {}
    exact: Optional[bool] = None
    if not tof and series.get("read"):
        matched = (series.get("matched") or {}).get("neutral") or []
        elements = {str(e) for e in matched}
        c13 = series.get("c13") or {}
        if "C" in elements and isinstance(c13.get("resolved"), bool):
            exact = c13["resolved"]
        source = "the series line test"
    else:
        matched = (tests.get("matched") or {}).get("neutral") or []
        elements = {str(e) for e in matched if e != "C"}
        if tof:
            elements &= {"Cl", "Br"}
        source = "the line tests over its files"
    texts = {
        element: f"own in-band isotope line ({element} of the neutral, {source})"
        for element in elements
    }
    return frozenset(elements & set(_counts(neutral))), texts, exact


def _rule_c(served: Optional[dict], neutral: str) -> tuple[str, Optional[bool]]:
    """Rule C's batch 13C fact (§8), where it holds: its text, and whether
    its range admits the formula's carbon count alone."""
    count = (served or {}).get("carbon_count") if isinstance(served, dict) else None
    if not isinstance(count, dict) or not count.get("fact"):
        return "", None
    carbons = _counts(neutral).get("C")
    exact = None
    if carbons is not None and count.get("carbon_range"):
        exact = str(count["carbon_range"]) == str(carbons)
    return (
        "own in-band isotope line 13C (batch rule C, "
        f"{count.get('n_used') or count.get('n_spectra')} spectra at predicted "
        "S/N 10 or more) (C of the neutral)",
        exact,
    )


def _route(record: Optional[dict]) -> str:
    """The route fact (§8), where it holds: two routes co-varying above the
    run's bar."""
    if not isinstance(record, dict) or not record.get("fact"):
        return ""
    best = max(
        (
            r
            for r in record.get("routes") or []
            if isinstance(r, dict) and r.get("clears")
        ),
        key=lambda r: r.get("r") or 0.0,
        default=None,
    )
    if best is None:
        return "two routes co-vary above the run's bar"
    return (
        f"two routes co-vary above the run's bar: {best.get('adduct')} and "
        f"{best.get('partner_adduct')} at r {best.get('r'):.2f} over "
        f"{best.get('n_spectra')} spectra (bar {best.get('bar')})"
    )


def _two_routes(record: Optional[dict], members: frozenset[str]) -> bool:
    """Whether two of the reagent's own routes see the reading: an anchor's
    route tag (§5.4). The other route's ion is one the pass does not reject
    (``members``): a refuted or ceiling-held pair makes no route. A formate
    alias takes the route fact away (:func:`_route`), not this tag: the
    contract's alias list for it is empty while the side channels are locked.
    """
    return any(
        isinstance(route, dict)
        and route.get("two_routes")
        and route.get("partner_id") in members
        for route in (record or {}).get("routes") or []
    )


def batch_pair(
    anchor: Any,
    members: Sequence[MemberLevel],
    record: dict,
    ctx: BatchContext,
) -> tuple[PairFacts, dict[str, str]]:
    """A batch peak's reading as the rules read it: one pooled pair.

    :param anchor: The batch peak.
    :param members: Its members whose run committed the consensus formula.
    :param record: Its record so far (:func:`fact_records`, with the line
        tests, the series line test and the amine facts).
    :param ctx: The batch's context.
    :return: The pair, and its competitors' names by ion.
    """
    split = record.get(BATCH_SPLIT) or {}
    pooled = record.get(PAIR_FACTS) or {}
    tests = pooled.get(ISOTOPE_LINES) or {}
    window = standing_calibrated_window_record(anchor) or {}
    served = standing_vetoes(anchor)
    tof = (ctx.instrument or {}).get("class") == "tof"
    tof_set = tof_test_set_record_of(anchor) or {}
    if tof_set and not batch_checks_record_reads(
        tof_set,
        anchor.consensus_ion_formula,
        anchor.consensus_formula,
        anchor.ionization_mechanism_id,
    ):
        tof_set = {}
    neutral = str(anchor.consensus_formula or "")
    adduct = str(split.get("channel") or "")
    competitors, names = _competitors(window, tests)
    label = split.get("label") or {}
    fluorine = pooled.get("fluorine") or {}
    lifted = set(fluorine.get("ladder_lifts_in") or [])
    unconfirmed = set(fluorine.get("unconfirmed_in") or []) - lifted
    lines, texts, exact = _lines(pooled, neutral, tof=tof)
    rule_c, rule_c_exact = _rule_c(served, neutral)
    label_line = (served or {}).get("label_line") if isinstance(served, dict) else None
    z = [abs(m.mass_z) for m in members if isinstance(m.mass_z, (int, float))]
    brightest = max(members, key=lambda m: (m.intensity or 0.0, m.sample_item_id))
    member_facts = brightest.facts or {}
    structures = (member_facts.get("formula_structures") or {}).get("count")
    silicon = tof_set.get("silicon") or {}
    pair = PairFacts(
        neutral=neutral,
        adduct=adduct,
        ion=anchor.consensus_ion_formula,
        polarity="positive" if adduct.endswith("+") else "negative",
        uronium=ctx.uronium,
        labelled=ctx.labelled,
        instrument=str((ctx.instrument or {}).get("class") or "orbitrap"),
        not_assessed=_not_assessed(ctx.instrument),
        no_window=_no_window(ctx, window, anchor.ionization_mode_id),
        vetoes=_vetoes(served),
        contradicted=_contradicted(tests),
        plausibility=next(
            (m.plausibility for m in members if m.plausibility is not None), None
        ),
        mass_z=max(z) if z else None,
        refuted_ladder="refuted" if fluorine.get("ladder_refuted_in") else "",
        exempt=any(m.named for m in members),
        nox_skeleton=bool((split.get("space") or {}).get("nox_skeleton")),
        lowconf=_lowconf(members),
        fluorine_unconfirmed=bool(unconfirmed),
        f_ladder_lift=bool(fluorine.get("f_ladder_lift")),
        tof_off_window=bool(tof_set.get("tof_off_window")),
        tof_silicon=bool(silicon.get("tof_silicon")),
        untestable=_untestable(split, window),
        competitors=competitors,
        ion_only=_ion_only(adduct, split, tof_set),
        **_split_of(neutral, split, pooled, tof_set, ctx, anchor.ionization_mode_id),
        label_ion=bool(label.get("ion")),
        label_channel=bool(label.get("adduct")),
        label_neutral=bool(label.get("neutral")),
        label_refused=isinstance(label_line, dict) and bool(label_line.get("alien")),
        amine=_amine(record, split),
        lines=lines,
        line_texts=texts,
        c13_exact=exact,
        rule_c=rule_c,
        rule_c_exact=rule_c_exact,
        route=_route(standing_route_fact_record(anchor)),
        structures=structures if isinstance(structures, int) else None,
        universe=universe_of(member_facts.get("name_universe")),
        n_files=len({m.sample_item_id for m in members}),
    )
    return pair, names


def _no_window(ctx: BatchContext, window: dict, mode: Optional[str]) -> str:
    """Why a batch peak has no calibrated window to enumerate its
    competitors in (no level), or empty: its own ionization mode's."""
    if mode in ctx.no_window_modes:
        return (
            "no sample of the batch peak's ionization mode calibrated alone and "
            "the mode's pooled core fell short: no run window to enumerate "
            "competitors in"
        )
    if "competitors" not in window:
        return (
            "the pass recorded no competitors for the reading in its ionization "
            "mode's window: run the batch's stages again"
        )
    return ""


def _untestable(split: dict, window: dict) -> str:
    """Why nothing could be enumerated or tested of a batch peak's reading
    (§4), or empty."""
    if split.get("unread"):
        return "nothing_enumerable"
    widened = (window.get("competitors") or {}).get("widened") or {}
    if isinstance(widened, dict) and widened.get("admitted") is False:
        return "outside_enumerable_space"
    return ""


def _ion_only(adduct: str, split: dict, tof_set: dict) -> str:
    if tof_set.get("acid_cluster") or any(
        same_channel(adduct, cluster) for cluster in ACID_CLUSTERS
    ):
        return scale.ION_ONLY_ACID_CLUSTER
    if split.get("ion_only") or (adduct and is_ion_only(adduct)):
        return scale.ION_ONLY_CHANNEL
    return ""


def _amine(record: dict, split: dict) -> Optional[tuple]:
    """The amine gate's calls on a uronium batch peak's ``[M+NH4]+``
    readings, each Y's tracking read for the gate's verdict."""
    amine = record.get(BATCH_AMINE)
    if not isinstance(amine, dict):
        return None
    tracking = {
        str(entry["formula"]): entry.get("tracking") or {}
        for entry in amine.get("readings") or []
        if isinstance(entry, dict) and entry.get("formula")
    }
    committed = frozenset(
        (str(found.get("formula")), str(found.get("mechanism")))
        for entry in amine.get("readings") or []
        if isinstance(entry, dict)
        for parent in entry.get("parents") or []
        if isinstance(parent, dict)
        for found in parent.get("present_as") or []
        if isinstance(found, dict)
    )
    return amine_calls(amine, committed, split=split, tracking=tracking)


# --- the series exclusion ---------------------------------------------------------

#: The units of a chain, in the order a tie between two ranks them.
_UNITS = ("CH2", "CF2")

#: The anchors an anchored chain needs (``series_chain.MIN_ANCHORS``).
MIN_ANCHORS = 2


def _chain_members(chain: dict, members: frozenset[str]) -> list[dict]:
    """A chain's members a pass can read: walked out from the pair at k 1
    and -1, each side stopping at its first member the pass rejected (a 5b,
    a ceiling, a reagent, nothing to enumerate), which a chain does not run
    over."""
    by_k = {m.get("k"): m for m in chain.get("members") or [] if isinstance(m, dict)}
    kept = []
    for sign in (1, -1):
        k = sign
        while k in by_k and by_k[k].get("pair_id") in members:
            kept.append(by_k[k])
            k += sign
    return sorted(kept, key=lambda m: m["k"])


def ch2_series(chains: dict, members: frozenset[str]) -> int:
    """The members of a pair's CH2 chain, itself included, that the pass does
    not reject: what the name hold counts (§7.0), whichever unit is best."""
    return 1 + max(
        (
            len(_chain_members(chain, members))
            for chain in chains.get("chains") or []
            if isinstance(chain, dict) and chain.get("unit") == "CH2"
        ),
        default=0,
    )


def series_out(
    chains: dict,
    names: Mapping[str, str],
    anchors: frozenset[str],
    members: frozenset[str],
    held_ions: frozenset[str],
) -> frozenset[str]:
    """The competitors a pair's series exclusion puts out (§5.4), read again
    from its recorded chains under the anchors the pass reads.

    The anchors are the chain members seen through two routes at their
    spacing that the pass levels as anchors (a member at 5a anchors
    nothing); the best chain is ranked by those anchors, then the anchors at
    any spacing, then members, then CH2 first; a competitor is out where
    that chain holds two anchors or more and the competitor's shift is a
    committed, unrejected ion at none of their k.

    :param chains: The pair's ``series_chains`` record.
    :param names: Its competitors' names by ion.
    :param anchors: The pairs the pass levels as anchors, by id.
    :param members: The pairs the pass does not reject, by id.
    :param held_ions: The ions of those pairs.
    """
    best = None
    for chain in chains.get("chains") or []:
        if not isinstance(chain, dict):
            continue
        kept = _chain_members(chain, members)
        if not kept:
            continue
        ks = [
            m["k"] for m in kept if m.get("anchor_by") and m.get("pair_id") in anchors
        ]
        unit = chain.get("unit")
        rank = (
            len(ks),
            sum(1 for m in kept if m.get("pair_id") in anchors),
            len(kept),
            -_UNITS.index(unit) if unit in _UNITS else -9,
        )
        if best is None or rank > best[0]:
            best = (rank, unit, frozenset(ks))
    if best is None or len(best[2]) < MIN_ANCHORS:
        return frozenset()
    _, unit, ks = best
    out = set()
    for test in chains.get("competitors") or []:
        if not isinstance(test, dict) or not test.get("tested"):
            continue
        hits = {
            hit.get("k")
            for hit in (test.get("committed_at") or {}).get(unit) or []
            if isinstance(hit, dict) and str(hit.get("ion")) in held_ions
        }
        if not hits & ks:
            name = names.get(str(test.get("ion")))
            if name:
                out.add(name)
    return frozenset(out)


# --- the urea cluster-partner rule ------------------------------------------------


def _y_of(neutral: str) -> Optional[str]:
    """Y = X + urea, the covalent reading of a urea cluster of X."""
    counts = _counts(neutral)
    if not counts:
        return None
    for element, n in {"C": 1, "H": 4, "N": 2, "O": 1}.items():
        counts[element] = counts.get(element, 0) + n
    return "".join(
        f"{e}{counts[e] if counts[e] != 1 else ''}"
        for e in ("C", "H", *sorted(set(counts) - {"C", "H"}))
        if counts.get(e)
    )


def partner_facts(
    index: int,
    pairs: Sequence[PairFacts],
    levels: Sequence[Level],
    traces: Mapping[tuple[str, str], Mapping[str, float]],
    route: Optional[dict],
    options: Options = FINAL_RUN,
) -> Optional[PartnerFacts]:
    """What the urea cluster-partner rule reads of a cluster pair: (a) its
    ``[M+H]+`` partner's level, (b) the route record's r of the pair, (e) Y
    committed as ``[M+H]+``, and Y committed on another adduct co-varying
    with the cluster at (b)'s bar, the r computed from the traces the route
    record reads with its own r; None for a pair the rule does not read."""
    pair = pairs[index]
    if not pair.uronium or pair.tof or not same_channel(pair.adduct, UREA_CLUSTER):
        return None
    partner_level = None
    for other, level in zip(pairs, levels):
        if other.neutral == pair.neutral and same_channel(other.adduct, "[M+H]+"):
            partner_level = level.level
    r, spectra = None, 0
    for entry in (route or {}).get("routes") or []:
        if isinstance(entry, dict) and same_channel(
            str(entry.get("partner_adduct") or ""), "[M+H]+"
        ):
            r, spectra = entry.get("r"), int(entry.get("n_spectra") or 0)
    y = _y_of(pair.neutral)
    y_mh = any(
        other.neutral == y and same_channel(other.adduct, "[M+H]+") for other in pairs
    )
    y_covarying = False
    if y is not None:
        residuals = common_trend_residuals(traces)
        for other in pairs:
            if other.neutral != y or same_channel(other.adduct, "[M+H]+"):
                continue
            found = route_r(
                residuals,
                (pair.neutral, pair.adduct),
                (other.neutral, other.adduct),
                min_spectra=options.cluster_partner_min_points,
            )
            if found.r is not None and found.r >= options.cluster_partner_min_r:
                y_covarying = True
    return PartnerFacts(
        partner_level=partner_level,
        r=r if isinstance(r, (int, float)) and math.isfinite(r) else None,
        spectra=spectra,
        y_committed=y_mh,
        y_covarying=y_covarying,
    )


def _traces(
    anchors: Sequence[Any],
    pairs: Mapping[str, PairFacts],
    members: Mapping[str, Sequence[MemberLevel]],
) -> dict[tuple[str, str], dict[str, float]]:
    """Each committed pair's trace: (neutral, adduct) -> sample -> height,
    the tallest of the batch peaks that read it (``route_facts.
    partition_traces``)."""
    traces: dict[tuple[str, str], dict[str, float]] = {}
    for anchor in anchors:
        pair = pairs.get(anchor.batch_peak_id)
        if pair is None:
            continue
        trace = traces.setdefault((pair.neutral, pair.adduct), {})
        for member in members.get(anchor.batch_peak_id, ()):
            height = member.intensity
            if height is not None and (
                member.sample_item_id not in trace
                or height > trace[member.sample_item_id]
            ):
                trace[member.sample_item_id] = height
    return traces


# --- the levels -------------------------------------------------------------------


def _can_anchor(pair: PairFacts) -> bool:
    """Whether its two routes can make a pair an anchor (§5.4): its committed
    neutral is plausible in its space as it is, before an element its own line
    opened for it (§7.0)."""
    own = next((r for r in pair.readings or () if r.committed), None)
    if own is None or not own.plausible or own.outside:
        return False
    return not pair.own_line


def _unrejected(ids: Sequence[str], levels: Sequence[Level]) -> frozenset[str]:
    """The pairs the pass does not reject (§4), by id. A pair under a 5a
    ceiling is not established: it is no member of a series, no route of
    another pair and no ion a competitor's shift can land on. One at 5a by
    its competitors alone still is, and anchors nothing."""
    rejected = {scale.LEVEL_5B, scale.REAGENT, scale.NOT_ASSESSED, None}
    return frozenset(
        i
        for i, level in zip(ids, levels)
        if level.level not in rejected and not level.ceilings
    )


def read_levels(
    anchors: Sequence[Any],
    members: Mapping[str, Sequence[MemberLevel]],
    records: dict[str, dict],
    ctx: BatchContext,
    *,
    options: Options = FINAL_RUN,
) -> dict:
    """Every batch peak's level, merged into its record; the run's counts.

    :param anchors: The batch's anchors.
    :param members: Anchor id -> its members (:func:`_members`).
    :param records: Anchor id -> its record (:func:`fact_records`, with the
        line tests, the series line test and the amine facts), mutated.
    :param ctx: The batch's context.
    """
    by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    ids = [anchor_id for anchor_id in records if anchor_id in by_id]
    built = [batch_pair(by_id[i], members.get(i, ()), records[i], ctx) for i in ids]
    pairs = [pair for pair, _ in built]
    names = [found for _, found in built]
    routes = [standing_route_fact_record(by_id[i]) for i in ids]
    windows = [standing_calibrated_window_record(by_id[i]) or {} for i in ids]
    member_ids = _unrejected(ids, decide_source(pairs, options=options)[0])
    held_ions = frozenset(str(by_id[i].consensus_ion_formula) for i in member_ids)
    pairs = [
        replace(
            pair, ch2_series=ch2_series(found.get("series_chains") or {}, member_ids)
        )
        for pair, found in zip(pairs, windows)
    ]

    def series(anchor_indexes: frozenset[int]) -> dict[int, frozenset[str]]:
        anchor_ids = frozenset(ids[k] for k in anchor_indexes)
        return {
            k: series_out(
                windows[k].get("series_chains") or {},
                names[k],
                anchor_ids,
                member_ids,
                held_ions,
            )
            for k in range(len(ids))
        }

    levels, passes = decide_source(
        pairs,
        options=options,
        two_routes=[
            _two_routes(route, member_ids) and _can_anchor(pair)
            for route, pair in zip(routes, pairs)
        ],
        series=series,
    )
    series_by = {int(k): frozenset(v) for k, v in passes["series_out"].items()}
    traces = _traces(anchors, dict(zip(ids, pairs)), members)
    final = []
    for k, (pair, level) in enumerate(zip(pairs, levels)):
        partner = partner_facts(k, pairs, levels, traces, routes[k], options)
        final.append(
            with_partner(
                pair, level, partner, options, series_out=series_by.get(k, frozenset())
            )
        )
    counts: Counter = Counter()
    for anchor_id, pair, level in zip(ids, pairs, final):
        record = records[anchor_id]
        peak = by_id[anchor_id]
        record["formula"] = peak.consensus_formula
        record["ion_formula"] = peak.consensus_ion_formula
        record["ionization_mechanism_id"] = peak.ionization_mechanism_id
        record.update(level_record(level, pair))
        record["members"] = dict(_member_levels(members.get(anchor_id, ())))
        record["members_level"] = members_level(record["members"])
        counts[level.level] += 1
    order = (*LEVELS, *scale.BUCKETS)
    return {
        "anchors_read": len(ids),
        "levels": {key: counts[key] for key in order if counts[key]},
        "unlevelled": counts[None],
        "series_passes": passes["passes"],
        "series_anchors": len(passes["anchors"]),
        "settled_by_cluster_partner": sum(
            1 for a, b in zip(levels, final) if a.level != b.level
        ),
    }


def still_read(anchors: Iterable[Any], records: dict[str, dict]) -> dict[str, dict]:
    """The records whose batch peak still reads what each was read for, as
    the write finds the ledger: a fold or a curation can land between the read
    and the write, outside and under the fold lock."""
    by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    return {
        anchor_id: record
        for anchor_id, record in records.items()
        if anchor_id in by_id
        and batch_checks_record_reads(
            record,
            by_id[anchor_id].consensus_ion_formula,
            by_id[anchor_id].consensus_formula,
            by_id[anchor_id].ionization_mechanism_id,
        )
    }


async def _write_records(sample_batch_id: str, records: dict[str, dict]) -> int:
    """Replace the batch's level records with this reading's, under the fold
    lock; every record an earlier one left comes off first.

    :return: How many batch peaks' records were left out, their reading having
        moved or gone since it was read.
    """
    async with async_session() as session:
        await _acquire_batch_fold_lock(session, sample_batch_id)
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.sample_batch_id == sample_batch_id
                    )
                )
            )
            .scalars()
            .all()
        )
        kept = still_read(anchors, records)
        for anchor in anchors:
            record = kept.get(anchor.batch_peak_id)
            provenance = dict(anchor.provenance or {})
            if record is None:
                if BATCH_LEVEL_KEY not in provenance:
                    continue
                provenance.pop(BATCH_LEVEL_KEY)
            else:
                provenance[BATCH_LEVEL_KEY] = engine_stated(record)
            anchor.provenance = provenance
        await touch_ledger(session, sample_batch_id)
        await session.commit()
    return len(records) - len(kept)


def batch_context(
    instrument: Optional[dict],
    no_window_modes: Iterable[Optional[str]],
    records: Mapping[str, dict],
    level_spaces: Iterable[dict] = (),
) -> BatchContext:
    """A batch's context, from its pass's records: the instrument class
    record, the ionization modes with no run window, each mode's level space,
    and the reagent its batch peaks' split spaces name."""
    profiles = {
        str((record.get(BATCH_SPLIT) or {}).get("space", {}).get("profile") or "")
        for record in records.values()
    }
    return BatchContext(
        instrument=instrument,
        no_window_modes=frozenset(no_window_modes),
        spaces={
            record.get("ionization_mode_id"): batch_spaces(record)
            for record in level_spaces
        },
        labelled="NO3_15N" in profiles,
        uronium="UR" in profiles,
    )


async def run_batch_levels(
    sample_batch_id: str,
    batch_peak_run_id: Optional[str] = None,
    *,
    instrument: Optional[dict] = None,
    no_window_modes: Iterable[Optional[str]] = (),
    level_spaces: Iterable[dict] = (),
    options: Options = FINAL_RUN,
) -> dict:
    """Record every batch peak's pooled facts and state its level.

    :param instrument: The batch's instrument class record, as the level
        stage's TOF test set recorded it (``tof_facts``).
    :param no_window_modes: The ionization modes with no run window, as the
        level stage's window sets recorded them (``batch_window``).
    :param level_spaces: Each ionization mode's level space, as the same step
        recorded it (``level_competitors.batch_level_spaces``).
    :return: The run's summary.
    """
    async with async_session() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.sample_batch_id == sample_batch_id
                    )
                )
            )
            .scalars()
            .all()
        )
        members = await _members(
            session, [anchor for anchor in anchors if reads_a_formula(anchor)]
        )
    records = fact_records(anchors, members, batch_peak_run_id=batch_peak_run_id)
    summary: dict[str, Any] = {}
    summary[ISOTOPE_LINES] = await record_line_tests(anchors, members, records)
    summary[SERIES_LINES] = await record_series_lines(
        sample_batch_id, anchors, records, summary[ISOTOPE_LINES]
    )
    async with async_session() as session:
        summary["amine_facts"] = await record_batch_amine(
            session, sample_batch_id, anchors, records
        )
    ctx = batch_context(instrument, no_window_modes, records, level_spaces)
    summary.update(read_levels(anchors, members, records, ctx, options=options))
    summary["level_rules"] = {
        "level_rules_version": RULES_VERSION,
        "scale": f"peaky {scale.SCALE_RELEASE}",
        "options": options.record(),
    }
    summary["anchors_moved"] = await _write_records(sample_batch_id, records)
    return summary


def levels_outcome(counts: dict, sample_batch_id: str) -> dict:
    """The controller result the background-task decorator reports from."""
    read = counts.get("anchors_read", 0)
    levels = ", ".join(
        f"{count} at {level}" for level, count in (counts.get("levels") or {}).items()
    )
    return {
        "status": "success",
        "message": (
            f"Read the identification level of {_plural(read, 'batch peak')} on "
            f"peaky's rules{': ' + levels if levels else ''}. No tier moved."
        ),
        "data": counts,
        "_notification_data": {"sample_batch_id": sample_batch_id},
    }


@api_controller_background_task(
    success_notification_rooms=["sample_batch_id"],
    success_reload=[("peak_assignment", "sample_batch_id")],
    error_notification_rooms=["sample_batch_id"],
)
async def read_batch_levels(
    sample_batch_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    batch_peak_run_id: str | None = None,
    instrument: dict | None = None,
    no_window_modes: list[str | None] | None = None,
    level_spaces: list[dict] | None = None,
) -> dict:
    """State the batch's identification levels, inside the pass's batch run
    (``batch_peak_run_id``), which every record names. Writes no member and
    no per-sample run; emits ``peak_assignment_reload`` so the ledgers
    refresh."""
    counts = await run_batch_levels(
        sample_batch_id,
        batch_peak_run_id=batch_peak_run_id,
        instrument=instrument,
        no_window_modes=no_window_modes or (),
        level_spaces=level_spaces or (),
    )
    return levels_outcome(counts, sample_batch_id)


__all__ = [
    "BatchContext",
    "MemberLevel",
    "batch_context",
    "batch_level_fields",
    "batch_level_record_of",
    "batch_pair",
    "fact_records",
    "level_columns",
    "levels_outcome",
    "partner_facts",
    "pooled_facts",
    "read_batch_levels",
    "read_levels",
    "row_batch_level",
    "run_batch_levels",
    "series_out",
    "standing_batch_level_record",
    "still_read",
]
