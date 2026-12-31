"""The level rules' inputs, read off the facts a run recorded.

``level_rules`` derives each letter from :class:`level_rules.PairFacts`, the
contract's terms for one pooled pair. This module builds one from what the
facts modules stored (``docs/dev/assignment_levels.md``, "The fact map"): a
sample's committed monoisotopic row and its run's records here, a batch
peak's pooled records in ``batch_level``. Nothing is measured here, and no
rule is applied: a value is read where the fact map names it, and a fact the
rules read and the run did not record is named (:func:`missing_facts`), so
the run is marked for a re-run rather than levelled on a guess.

A sample's row is one file alone (every file-count minimum 1, the contract's
"adapted" mode, §10.1): no time series, so the amine gate takes its
no-time-series path; no batch checks, so no veto; no route fact and no series
exclusion, which a batch reads.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.level_rules import (
    LOWCONF_EVIDENCE,
    AmineCall,
    Competitor,
    PairFacts,
    Reading,
    Universe,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    AMINE,
    COMPETITORS,
    FORMULA_STRUCTURES,
    NAME_UNIVERSE,
    PEAK_FACTS,
    SPLIT,
)
from mascope_backend.api.new.peak_assignments.row_sources import named_by_a_list
from mascope_tools.composition.decompositions import (
    WINDOW_ISOBAR,
    is_ion_only,
    same_channel,
)


#: The per-row facts a sample's level reads, each a key of
#: ``provenance.peak_facts``, recorded by the level stage before it reads them.
ISOTOPE_LINES = "isotope_lines"
FLUORINE = "fluorine"
CF2_LADDER = "cf2_ladder"

#: The facts a row of a calibrated, assessed sample must carry for its level
#: to be read; a run whose rows lack one is marked for a re-run.
ROW_FACTS = (COMPETITORS, ISOTOPE_LINES, SPLIT, FORMULA_STRUCTURES, NAME_UNIVERSE)

#: The acid cluster, an ion-only channel the contract names apart (§1.3).
ACID_CLUSTERS = ("[M+HNO3+NO3]-", "[M+H^NO3+^NO3]-")

#: How many competitors a row's record lists; the rest are counted only.
LISTED_COMPETITORS = 25


@dataclass(frozen=True)
class RunFacts:
    """What a sample's level reads of its run beside the row.

    :ivar notation_by_id: The run's mechanisms by id.
    :ivar polarity: ``negative`` or ``positive``.
    :ivar uronium: Whether the reagent is uronium.
    :ivar labelled: Whether the reagent clusters on the labelled nitrate.
    :ivar instrument_class: The run's ``measurement_model.instrument_class``
        record, or None where the run recorded none.
    :ivar calibrated_alone: Whether the sample calibrated alone
        (``measurement_model.calibrated_window``), or None where unrecorded.
    :ivar nox_skeleton: Whether the run reads organonitrate skeletons.
    :ivar committed: The run's committed monoisotopic readings, as
        ``(formula, mechanism notation)``.
    """

    notation_by_id: Mapping[str, str] = field(default_factory=dict)
    polarity: str = "negative"
    uronium: bool = False
    labelled: bool = False
    instrument_class: Optional[dict] = None
    calibrated_alone: Optional[bool] = None
    nox_skeleton: bool = False
    committed: frozenset[tuple[str, str]] = frozenset()


def run_facts(
    rows: Iterable[dict],
    *,
    notation_by_id: Mapping[str, str],
    measurement_model: Optional[dict],
    profile_name: Optional[str],
    nox_skeleton: bool = False,
) -> RunFacts:
    """A run's :class:`RunFacts`, from its rows and its records.

    :param rows: The run's rows.
    :param notation_by_id: Its mechanisms by id.
    :param measurement_model: Its ``measurement_model`` record (the instrument
        class and the calibrated window under it).
    :param profile_name: Its reagent profile's name (``NO3``, ``UR``, ...).
    :param nox_skeleton: Whether it reads organonitrate skeletons.
    """
    rows = list(rows)
    model = measurement_model if isinstance(measurement_model, dict) else {}
    window = model.get("calibrated_window")
    committed = frozenset(
        (
            str(row.get("assigned_formula")),
            str(notation_by_id.get(str(row.get("ionization_mechanism_id"))) or ""),
        )
        for row in rows
        if row.get("role") == "M0" and row.get("assigned_formula")
    )
    return RunFacts(
        notation_by_id=dict(notation_by_id),
        polarity=_polarity(rows, notation_by_id),
        uronium=profile_name == "UR",
        labelled=profile_name == "NO3_15N",
        instrument_class=model.get("instrument_class")
        if isinstance(model.get("instrument_class"), dict)
        else None,
        calibrated_alone=window.get("calibrated_alone")
        if isinstance(window, dict)
        else None,
        nox_skeleton=nox_skeleton,
        committed=committed,
    )


def _polarity(rows: Iterable[dict], notation_by_id: Mapping[str, str]) -> str:
    """A run's polarity, read off its committed channels' charge."""
    for row in rows:
        notation = str(
            notation_by_id.get(str(row.get("ionization_mechanism_id"))) or ""
        )
        if notation.endswith("+") or notation.endswith("+."):
            return "positive"
        if notation.endswith("-") or notation.endswith("-."):
            return "negative"
    return "negative"


def facts_of(row: dict) -> dict:
    """A row's facts record (``provenance.peak_facts``), or an empty one."""
    provenance = row.get("provenance") or {}
    facts = provenance.get(PEAK_FACTS) if isinstance(provenance, dict) else None
    return facts if isinstance(facts, dict) else {}


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def not_assessed(record: Optional[dict]) -> str:
    """Why a sample alone is not assessed (``NA``, §1.2, §10.1), or empty: a
    run is assessed on its own only on an Orbitrap-class file; a TOF's
    per-sample rows stay ``NA``, its batch reads it."""
    if not isinstance(record, dict):
        return ""
    if record.get("class") == "orbitrap" and record.get("assessed") is not False:
        return ""
    r200 = _number(record.get("r200"))
    if record.get("class") is None:
        return "no width model: the instrument class is unknown"
    if record.get("class") == "tof":
        width = f"width model R(200) = {r200:,.0f} < 50,000" if r200 else "a TOF file"
        return f"{width}; a TOF's samples are assessed by their batch only"
    return f"not assessed ({record.get('reason') or record.get('class')})"


def missing_facts(row: dict, run: RunFacts) -> list[str]:
    """The facts a sample row's level reads that its run did not record: a
    run whose rows lack one is marked for a re-run, never levelled on a
    guess. Empty where the row can be levelled."""
    missing = []
    if run.instrument_class is None:
        missing.append("measurement_model.instrument_class")
        return missing
    if not_assessed(run.instrument_class):
        return missing
    if run.calibrated_alone is None:
        missing.append("measurement_model.calibrated_window")
        return missing
    if not run.calibrated_alone:
        return missing
    facts = facts_of(row)
    if not facts:
        return [PEAK_FACTS]
    missing.extend(key for key in ROW_FACTS if key not in facts)
    return missing


def _competitors(facts: dict) -> tuple[Competitor, ...]:
    """The competitors of a row's record, each with the test that put it out
    where the line tests excluded it; the competitors the record counts
    beyond the ones it lists stand, untested."""
    record = facts.get(COMPETITORS) or {}
    tests = (facts.get(ISOTOPE_LINES) or {}).get("source") or {}
    excluded = {}
    for entry in tests.get("excluded") or []:
        if isinstance(entry, dict) and entry.get("ion"):
            test = next((t for t in ("a", "b", "c", "k") if entry.get(t)), None)
            if test is not None:
                excluded[str(entry["ion"])] = test
    found: list[Competitor] = []
    listed = [e for e in record.get("competitors") or [] if isinstance(e, dict)]
    for entry in listed:
        ion = str(entry.get("ion") or "")
        line = " line of " in ion or "isotope_line" in (entry.get("sources") or [])
        found.append(
            Competitor(
                name=_competitor_name(entry),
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
            found.append(Competitor(name=_competitor_name(entry), counted=False))
    return tuple(found)


def _competitor_name(entry: dict) -> str:
    """How a competitor reads: its readings, ``<neutral> <adduct>``, else its
    ion (an isotope line's ``<label> line of <ion>`` among them)."""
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


def _contradicted(facts: dict) -> tuple[tuple[str, str], ...]:
    """The committed reading's own-line tests that refute it (§5.3)."""
    source = (facts.get(ISOTOPE_LINES) or {}).get("source") or {}
    if not source.get("contradicted"):
        return ()
    found = []
    for line in source.get("a") or []:
        if isinstance(line, dict):
            found.append(
                (
                    "a",
                    f"its {line.get('line')} line {line.get('what')} in "
                    f"{line.get('bad')} of {line.get('tested')} testable files",
                )
            )
    for line in source.get("b") or []:
        if isinstance(line, dict):
            found.append(
                (
                    "b",
                    f"an in-band {line.get('line')} line of {line.get('of')} it "
                    "predicts nothing comparable at",
                )
            )
    c = source.get("c")
    if isinstance(c, dict) and c.get("verdict") == "contradicts":
        found.append(
            (
                "c",
                f"the observed carbon count {c.get('observed')} against its "
                f"{c.get('carbons')}",
            )
        )
    return tuple(found)


def _readings(split: dict) -> tuple[Optional[tuple[Reading, ...]], tuple[Reading, ...]]:
    """The decompositions of a row's split record, and the locked ones."""
    if not split or split.get("unread"):
        return None, ()

    def reading(entry: dict) -> Reading:
        return Reading(
            neutral=str(entry.get("formula") or ""),
            adduct=str(entry.get("mechanism") or ""),
            committed=bool(entry.get("committed")),
            plausible=bool(entry.get("plausible")) and bool(entry.get("formula")),
            outside=tuple(entry.get("outside") or ()),
            isobar=entry.get("reagent")
            if entry.get("window") == WINDOW_ISOBAR
            else None,
            fails=entry.get("fails"),
        )

    readings = tuple(
        reading(e) for e in split.get("readings") or [] if isinstance(e, dict)
    )
    locked = tuple(
        reading(e)
        for e in split.get("locked") or []
        if isinstance(e, dict) and e.get("plausible")
    )
    return readings, locked


def _ion_only(adduct: str, split: dict, *, record_made: bool) -> str:
    """The ion-only kind of a reading (§3.2), or empty."""
    if any(same_channel(adduct, cluster) for cluster in ACID_CLUSTERS):
        return scale.ION_ONLY_ACID_CLUSTER
    if split.get("ion_only") or is_ion_only(adduct):
        return scale.ION_ONLY_CHANNEL
    return scale.ION_ONLY_RECORD if record_made else ""


#: The parents of Y whose presence the amine gate asks by name (§6.5).
URONIUM_PARENTS = ("[M+H]+", "[M+CH4N2O+H]+")


def amine_calls(
    record: Optional[dict],
    committed: frozenset[tuple[str, str]],
    *,
    tracking: Optional[Mapping[str, dict]] = None,
) -> Optional[tuple[AmineCall, ...]]:
    """The amine gate's calls on a row's ``[M+NH4]+`` readings (§6.5), in the
    gate's order, from what the amine facts recorded of each reading Y:

    1. Si in Y: kept, and the keep pins the split.
    2. Y protected (a target library's row, a reference list naming it, a
       person's row): kept, pinned.
    3. The verdict: on a batch, Y's NH4 trace against its parents' (a
       ``tracking`` record; kept as a tag, never a pin); alone, the
       no-time-series path: present where Y is committed under a uronium
       parent by name.
    4. Otherwise: an amine Y + NH3 that is valence-impossible keeps the NH4
       reading, pinned and unconfirmed; a multifunctional Y keeps it by
       default, open, unless its parents are absent; a weak Y is re-read as
       the amine.

    :param record: The row's (or batch peak's) amine facts.
    :param committed: The source's committed readings, ``(formula,
        mechanism)``, which the gate's own parent lookup reads by name.
    :param tracking: Per Y, its tracking record on a batch; None alone.
    """
    if not isinstance(record, dict):
        return None
    calls = []
    for entry in record.get("readings") or []:
        if not isinstance(entry, dict) or not entry.get("formula"):
            continue
        y = str(entry["formula"])
        admissible = entry.get("admissible") if "admissible" in entry else None
        weak = entry.get("class") == "weak"
        amine = entry.get("amine") or {}
        if entry.get("si"):
            calls.append(
                AmineCall(
                    y, True, True, "Si (siloxane NH4 adducts are real)", admissible
                )
            )
            continue
        if entry.get("protected"):
            calls.append(AmineCall(y, True, True, "protected identity", admissible))
            continue
        verdict, how = _amine_verdict(
            y,
            entry,
            committed,
            (tracking or {}).get(y) if tracking is not None else None,
        )
        if verdict == "keep":
            calls.append(AmineCall(y, True, False, how, admissible, tracks=True))
            continue
        if amine.get("possible") is False:
            calls.append(
                AmineCall(
                    y,
                    True,
                    True,
                    f"amine {amine.get('formula')} valence-impossible (kept unconfirmed; {how})",
                    admissible,
                )
            )
        elif not weak and verdict != "presence-reread":
            calls.append(
                AmineCall(
                    y,
                    True,
                    False,
                    f"multifunctional oxygenate kept as the NH4 adduct by default ({how})",
                    admissible,
                )
            )
        else:
            calls.append(AmineCall(y, False, False, how, admissible))
    return tuple(calls)


#: The gate's thresholds (peaky's ``AMINE_R_MIN``, ``AMINE_R_REJECT``,
#: ``AMINE_MIN_OVERLAP``): r against a shaped parent over two-hour bins.
AMINE_R_MIN = 0.6
AMINE_R_REJECT = 0.2
AMINE_MIN_BINS = 12


def _amine_verdict(
    y: str, entry: dict, committed: frozenset[tuple[str, str]], tracking: Optional[dict]
) -> tuple[str, str]:
    """The gate's verdict on Y and what it says: on a batch from Y's
    tracking record, alone by Y's presence under a uronium parent."""
    present = any(
        (y, parent) in committed
        or any((y, alias) in committed for alias in _spellings(parent))
        for parent in URONIUM_PARENTS
    )
    if tracking is None:
        return (
            "presence-keep" if present else "presence-reread",
            "no time series: nothing can be confirmed",
        )
    best = _best_parent(tracking)
    if best is None:
        return (
            ("presence-cap", "parent flat, adduct unconfirmable")
            if present
            else ("presence-reread", "parent channels absent")
        )
    r, bins = best
    if r >= AMINE_R_MIN:
        return (
            "keep",
            f"tracks its own [M+H]+/urea parent, r {r:.2f} over {bins} 2-h bins",
        )
    if r <= AMINE_R_REJECT:
        return "reject", f"independent time trace, r {r:.2f}"
    return "ambiguous", f"only weak tracking, r {r:.2f}"


def _spellings(parent: str) -> tuple[str, ...]:
    return ("[M+(CH4N2O)H]+",) if parent == "[M+CH4N2O+H]+" else ()


def _best_parent(tracking: dict) -> Optional[tuple[float, int]]:
    """Y's best r against a shaped parent over enough bins, from its
    tracking record (``amine_facts``); None where none is testable."""
    best = None
    for parent in tracking.get("parents") or tracking.get("tracking") or []:
        if not isinstance(parent, dict) or not parent.get("shaped"):
            continue
        r, bins = _number(parent.get("r")), int(parent.get("bins") or 0)
        if r is None or bins < AMINE_MIN_BINS:
            continue
        if best is None or r > best[0]:
            best = (r, bins)
    return best


def universe_of(record: Optional[dict]) -> Optional[Universe]:
    """The name universe's verdict of a row's record (MAS-1706)."""
    if not isinstance(record, dict):
        return None
    return Universe(
        evaluable=bool(record.get("evaluable")),
        n=record.get("n"),
        lift=bool(record.get("lift")),
        name=record.get("name"),
        why=str(record.get("not_evaluated") or record.get("detail") or ""),
    )


def _lines(facts: dict, *, orbitrap: bool) -> tuple[frozenset[str], dict[str, str]]:
    """The neutral's elements an own in-band line gives one file alone
    (§5.3, §8): the line tests' matched elements of the neutral, C only by
    the 13C gate on an Orbitrap (a line at predicted S/N 10 in the run's own
    band, or the fixed one)."""
    tests = facts.get(ISOTOPE_LINES) or {}
    source = tests.get("source") or {}
    matched = source.get("matched") or {}
    elements = {str(e) for e in matched.get("neutral") or [] if e != "C"}
    gate = tests.get("c13_gate") or {}
    texts = {e: f"own in-band isotope line ({e} of the neutral)" for e in elements}
    if orbitrap and gate.get("fact"):
        elements.add("C")
        texts["C"] = (
            f"own in-band isotope line 13C (the 13C gate, "
            f"{gate.get('source') or 'fixed'} band) (C of the neutral)"
        )
    return frozenset(elements), texts


def sample_pair(row: dict, run: RunFacts, *, record_made: bool = False) -> PairFacts:
    """A sample's committed monoisotopic row as the rules read it: one file
    alone.

    :param row: The row, with its stored provenance.
    :param run: Its run's facts.
    :param record_made: Whether the row was made by no stage of the run (a
        person's row, a batch's listed species): ion-only, 4c at best.
    """
    provenance = row.get("provenance") or {}
    facts = facts_of(row)
    neutral = str(row.get("assigned_formula") or "")
    adduct = str(run.notation_by_id.get(str(row.get("ionization_mechanism_id"))) or "")
    record = run.instrument_class
    na = not_assessed(record)
    no_window = ""
    if not na and run.calibrated_alone is False:
        no_window = (
            "the sample is not calibrated (needs 20 isotope-backed core rows), so "
            "there is no calibrated window to enumerate competitors in"
        )
    split = facts.get(SPLIT) or {}
    readings, locked = _readings(split)
    label = split.get("label") or {}
    competitors = facts.get(COMPETITORS) or {}
    widened = competitors.get("widened") or {}
    untestable = ""
    if split.get("unread"):
        untestable = "nothing_enumerable"
    elif isinstance(widened, dict) and widened.get("admitted") is False:
        untestable = "outside_enumerable_space"
    fluorine = facts.get(FLUORINE) or {}
    ladder = facts.get(CF2_LADDER) or {}
    lifts = bool(ladder.get("lifts"))
    refuted = ladder.get("refuted_by")
    evidence = _number(provenance.get("evidence"))
    lines, texts = _lines(facts, orbitrap=(record or {}).get("class") == "orbitrap")
    structures = (facts.get(FORMULA_STRUCTURES) or {}).get("count")
    return PairFacts(
        neutral=neutral,
        adduct=adduct,
        ion=row.get("ion_formula"),
        polarity=run.polarity,
        uronium=run.uronium,
        labelled=run.labelled,
        instrument=str((record or {}).get("class") or "orbitrap"),
        not_assessed=na,
        no_window=no_window,
        contradicted=_contradicted(facts),
        plausibility=_number(provenance.get("plausibility")),
        mass_z=_number(provenance.get("mass_z")),
        refuted_ladder=str(refuted.get("by")) if isinstance(refuted, dict) else "",
        exempt=named_by_a_list(row),
        nox_skeleton=run.nox_skeleton,
        lowconf=evidence is not None and evidence < LOWCONF_EVIDENCE,
        fluorine_unconfirmed=bool(fluorine.get("unconfirmed")) and not lifts,
        f_ladder_lift=lifts and not ladder.get("full"),
        untestable=untestable,
        competitors=_competitors(facts),
        ion_only=_ion_only(adduct, split, record_made=record_made),
        readings=readings,
        locked=locked,
        label_ion=bool(label.get("ion")),
        label_channel=bool(label.get("adduct")),
        label_neutral=bool(label.get("neutral")),
        amine=amine_calls(facts.get(AMINE), run.committed) if run.uronium else None,
        lines=lines,
        line_texts=texts,
        structures=structures if isinstance(structures, int) else None,
        universe=universe_of(facts.get(NAME_UNIVERSE)),
    )


__all__ = [
    "ROW_FACTS",
    "RunFacts",
    "amine_calls",
    "facts_of",
    "missing_facts",
    "not_assessed",
    "run_facts",
    "sample_pair",
    "universe_of",
]
