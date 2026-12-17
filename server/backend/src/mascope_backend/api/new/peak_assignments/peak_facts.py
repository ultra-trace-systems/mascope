"""What was measured on a committed row's peak, recorded with no verdict.

The facts are the first of the three parts ``docs/dev/assignment_levels.md``
names: what the run measured, which the identification level and the tier
(the engine's disposition) both read and neither decides. The level and the
tier never read each other (``tooling/structure.py`` names the modules of each
side and fails a pull request that crosses).

A committed monoisotopic row carries its facts under :data:`PEAK_FACTS`, one
entry per fact the run measured on it, each a record with the sentence that
says it (``detail``) and no rule or cap:

* :data:`ABSENT_LINE`: a line of its predicted envelope the detectability
  gate asks for is not in the spectrum (``line_facts``);
* :data:`UNREAD_LINE`: lines the gate asks for could not be read, where none
  is absent (``line_reading.read_line``);
* :data:`UNRESOLVED_PEAK`: the instrument did not separate its peak from a
  neighbour, and no other channel of the run commits its neutral on a peak it
  separated (``peak_separation``);
* :data:`SEPARATED_THROUGH`: the run's other channels that commit its neutral
  on a peak the instrument separated, where any partner's peak was read;
* :data:`RIVALS`: each rival of its measured shortlist, with the test that put
  it out or ``open`` (``rival_tests``);
* :data:`NAME_UNIVERSE`: the compounds the reference sources know for its
  neutral formula, by role, uncapped, and whether one of them lifts
  (``name_universe``);
* :data:`FORMULA_STRUCTURES`: how many structures its neutral formula permits
  by enumeration, or why it was not enumerated (:func:`formula_structures`),
  the fact peaky's level 2c reads;
* :data:`SPLIT`: the decompositions of its ion over the reference's grid, each
  with its plausibility and the context window's verdict, the readings only a
  locked side channel gives, and the label's pin inputs (``split_facts``).
* :data:`AMINE`: on a uronium run, what the amine gate and the NH4
  admissibility rule read of each ``[M+NH4]+`` reading of its ion: Si, the
  neutral's class, the amine's valence, who protects it, and its uronium
  parents' ions in the run (``amine_facts``);
* :data:`COMPETITORS`: every ion of the level space inside its calibrated
  window, with its sources, the ions only the shadow space or the context's
  windows keep out, and the space it was levelled in (``level_competitors``);
* :data:`OWN_LINE_OPEN`: whether its own 37Cl or 81Br line opens its halogen
  for it alone, and the count it verifies (``level_competitors``).

The tiering pass records the first four and :data:`FORMULA_STRUCTURES` on
every monoisotopic row it judges (``tiering.apply_tiering``). A hand row asked
its lines records the first two (``line_facts.ask_lines``), and the pass that
asks a person's choice of the spectrum records :data:`FORMULA_STRUCTURES` on
each of its monoisotopic rows (``pipeline``). The level stage records the
rivals, the split, the amine facts, the competitors and the
own-line opening before it reads them. A tier rule cites the fact it
reads; the level reads the fact (:func:`fact_of`). A row recorded before the facts had a record
of their own carries the first three as its tier reasons only, of the same
names, and :func:`fact_of` reads them there: the one fallback.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from mascope_backend.api.new.peak_assignments.mass_gate import TRACKING_UNTRACKED
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_ISO_CHILD
from mascope_tools.composition.formula_structures import ENUM_RULES, count_structures


#: The provenance block a committed monoisotopic row's facts are recorded in.
PEAK_FACTS = "peak_facts"

#: The facts, each also the name of the tier rule that cites it.
ABSENT_LINE = "absent_line"
UNREAD_LINE = "unread_line"
UNRESOLVED_PEAK = "unresolved_peak"

#: The run's other channels committing the row's neutral on a peak the
#: instrument separated. Also the key of the same list in the row's
#: cross-channel record, where the ledger's reads and the SDK show it.
SEPARATED_THROUGH = "separated_through"

#: The rivals of the row's measured shortlist, each with the test that put it
#: out (``rival_tests.judge_rival``).
RIVALS = "rivals"

#: The name universe's verdict on the row's neutral formula
#: (``mascope_reference.universe``), which level 3c reads.
NAME_UNIVERSE = "name_universe"

#: How many structures the row's neutral formula permits by enumeration
#: (:func:`formula_structures`).
FORMULA_STRUCTURES = "formula_structures"

#: The decompositions of the row's ion, the split's facts
#: (``split_facts.record_splits``).
SPLIT = "split"

#: What the amine gate and the NH4 admissibility rule read of each
#: ``[M+NH4]+`` reading of the row's ion, on a uronium run
#: (``amine_facts.record_amine_facts``).
AMINE = "amine"

#: Every ion of the level space inside the row's calibrated window, the
#: engine's alternatives and the isotope lines that join them, and those the
#: shadow or the context's windows keep out (``level_competitors``).
COMPETITORS = "competitors"

#: Whether the row's own 37Cl or 81Br line opens its halogen for it alone, on a
#: urea or charge-transfer Orbitrap run (``level_competitors.own_line_open``).
OWN_LINE_OPEN = "own_line_open"

#: The provenance block a monoisotopic row carries: the lines of its predicted
#: envelope the absent-line rule asked about, and what the spectrum held at
#: each, so the inspector can list the lines that were not found and the chart
#: draw them.
PREDICTED_ENVELOPE = "predicted_envelope"

#: The provenance block a monoisotopic row carries where the run read its
#: peak's width: whether the instrument separated the peak from every peak
#: beside it that counts (``peak_separation.NEIGHBOUR_HEIGHT_FLOOR``), and the
#: nearest one it did not.
PEAK_SEPARATION = "peak_separation"

#: Where :func:`fact_of` read a fact of a row recorded before :data:`PEAK_FACTS`.
TIER_REASONS = "tier_reasons"
CROSS_CHANNEL = "cross_channel"

#: The facts the fallback reads off a tier reason of the same name.
_IN_TIER_REASONS = frozenset({ABSENT_LINE, UNREAD_LINE, UNRESOLVED_PEAK})

#: What a tier reason carries beside its fact.
_VERDICT_KEYS = frozenset({"rule", "caps"})


def provenance_of(row: dict) -> dict:
    """A row's provenance block, put on the row where it has none."""
    provenance = row.get("provenance")
    if not isinstance(provenance, dict):
        provenance = {}
        row["provenance"] = provenance
    return provenance


def open_facts(row: dict) -> dict:
    """A row's facts record, made empty where it has none."""
    provenance = provenance_of(row)
    facts = provenance.get(PEAK_FACTS)
    if not isinstance(facts, dict):
        facts = {}
        provenance[PEAK_FACTS] = facts
    return facts


def start_facts(row: dict) -> dict:
    """A fresh facts record on a row, dropping one an earlier round left.

    The tiering pass judges the ledger again each round of the judging loop,
    and a fact that no longer holds must not survive into the next.
    """
    facts: dict = {}
    provenance_of(row)[PEAK_FACTS] = facts
    return facts


def record_fact(row: dict, name: str, fact: Any) -> None:
    """Record a fact of a row, or drop it where the run measured none."""
    facts = open_facts(row)
    if fact is None:
        facts.pop(name, None)
    else:
        facts[name] = fact


def fact_of(row: dict, name: str) -> tuple[Any, str]:
    """A fact of a row, and the record it was read from.

    Read from the row's :data:`PEAK_FACTS`. A row without that record was
    recorded before the facts had one, and this is the one place they are read
    otherwise: :data:`ABSENT_LINE`, :data:`UNREAD_LINE` and
    :data:`UNRESOLVED_PEAK` off the tier reason of the same name, less its
    ``rule`` and ``caps``, and :data:`SEPARATED_THROUGH` off the row's
    cross-channel record. Each fact is recorded where its tier reason was
    written, so both kinds of row read alike.

    :param row: A committed row.
    :param name: The fact.
    :return: The fact, None where the row carries none; and :data:`PEAK_FACTS`,
        or the record the fallback read it from.
    """
    provenance = row.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    facts = provenance.get(PEAK_FACTS)
    if isinstance(facts, dict):
        return facts.get(name), PEAK_FACTS
    # The fallback, for a row recorded before MAS-1650.
    if name == SEPARATED_THROUGH:
        cross_channel = provenance.get(CROSS_CHANNEL)
        if isinstance(cross_channel, dict):
            return cross_channel.get(SEPARATED_THROUGH), CROSS_CHANNEL
        return None, CROSS_CHANNEL
    if name in _IN_TIER_REASONS:
        for reason in provenance.get(TIER_REASONS) or []:
            if isinstance(reason, dict) and reason.get("rule") == name:
                fact = {k: v for k, v in reason.items() if k not in _VERDICT_KEYS}
                return fact, TIER_REASONS
        return None, TIER_REASONS
    return None, PEAK_FACTS


def formula_structures(formula: str | None) -> dict:
    """How many structures a neutral formula permits, as a row's fact.

    Peaky's level 2c is a 4a whose neutral formula permits a single structure
    by enumeration (``mascope_tools.composition.formula_structures``). A fact
    of the formula alone: the count, None where the formula was not
    enumerated, with the sentence that says it and the rules it was counted
    under.

    :param formula: The row's neutral formula (``assigned_formula``).
    :return: ``count``, ``peroxide`` (counted with O-O bonds, none without one
        passing), ``rules`` and ``detail``.
    """
    result = count_structures(str(formula or ""))
    return {
        "count": result.count,
        "peroxide": result.peroxide,
        "rules": ENUM_RULES,
        "detail": result.text,
    }


def record_formula_structures(row: dict) -> None:
    """Record on a committed row how many structures its neutral permits."""
    record_fact(
        row, FORMULA_STRUCTURES, formula_structures(row.get("assigned_formula"))
    )


def isotope_lines(committed: Iterable[dict]) -> dict[str, list[dict]]:
    """Each monoisotopic row's committed isotopologue rows, by the row's id.

    Read off the ledger as it stands, as the minor-channel cap reads it
    (``engine.cap_second_channel``): a line the run committed as the
    row's own is one the fit expected the spectrum to show and found there.

    :param committed: The run's committed rows.
    :return: Owner id -> its isotopologue rows, in ledger order.
    """
    lines: dict[str, list[dict]] = defaultdict(list)
    for row in committed:
        owner_id = row.get("owner_peak_assignment_id")
        if row.get("role") == ROLE_ISO_CHILD and owner_id:
            lines[str(owner_id)].append(row)
    return lines


def follows_its_owner(line: dict) -> bool:
    """Whether an isotopologue row is a second observation of its owner's ion.

    Every committed line is, unless the mass gate found its error does not
    follow its owner's even allowing for its own noise and the peaks beside it
    (``mass_gate.TRACKING_UNTRACKED``). The gate's word for such a line is that
    it corroborates nothing, including itself: a peak inside the matching window
    by coincidence, which on a TOF's window is common. A line in doubt still
    counts - a faint line placed as well as its noise lets it be is still a line
    - and so does one no gate has read.
    """
    gate = provenance_of(line).get("mass_gate") or {}
    return gate.get("tracking") != TRACKING_UNTRACKED


def _count_word(count: int) -> str:
    return {1: "one", 2: "two", 3: "three"}.get(count, str(count))


def _percent(value: float) -> str:
    """A share as a percentage, finer where it is under one."""
    return f"{value:.1%}" if value >= 0.01 else f"{value:.2%}"


__all__ = [
    "ABSENT_LINE",
    "AMINE",
    "FORMULA_STRUCTURES",
    "NAME_UNIVERSE",
    "PEAK_FACTS",
    "PEAK_SEPARATION",
    "PREDICTED_ENVELOPE",
    "RIVALS",
    "SEPARATED_THROUGH",
    "SPLIT",
    "UNREAD_LINE",
    "UNRESOLVED_PEAK",
    "fact_of",
    "follows_its_owner",
    "formula_structures",
    "isotope_lines",
    "open_facts",
    "provenance_of",
    "record_fact",
    "record_formula_structures",
    "start_facts",
]
