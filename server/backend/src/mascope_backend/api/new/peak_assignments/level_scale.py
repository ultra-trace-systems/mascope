"""The identification level's scale: its codes, buckets and claims, and the
words of the columns its rules write.

Decision 40 (MAS-1633) takes the scale and its rules from peaky, as its
contract states them (peaky's ``docs/EVIDENCE_LEVELS.md`` at the hand-over's
tag ``v0.11.0b1``, scale 0.13.0; ``docs/dev/assignment_levels.md``). This
module holds the vocabulary alone, the one place a level code is named; the
rules that give a row one are ``level_rules``, and the facts they read are the
facts modules'.

The scale is Schymanski et al.'s (2014), adapted to chemical ionization,
numbered downward, 1 best. At levels 4 and 5 the letter is a rank (4a above 4b
above 4c); at levels 2 and 3 it is a kind of evidence, never a rank:

== ====================================================================
1  confirmed by an authentic standard: a review only
2a a library spectrum: a review only
2b MS2 diagnostics leaving one structure: a review only
2c 4a, and the neutral formula permits one structure, by enumeration
3a data and a list agree: off for the rules, a review only
3b a class from MS2 data on a 4a: not built here (no MS2 facts yet)
3c the split pinned, and one compound is known for the neutral formula in
   the name universe, named by a lifting source
3d a homologue series: off for the rules, a review only
4a the split pinned, and a positive fact
4b the neutral formula by exclusion: the split pinned, no positive fact
4c the ion formula only: the split open, or an ion-only channel
5a a competitor ion left in the calibrated window, or a 5a ceiling
5b rejected by a check, or nothing could be enumerated or tested
== ====================================================================

Two buckets sit beside the levels, never inside them: ``reagent`` (a neutral
made of the reagent's own molecules, read on a reagent channel) and ``NA``
(not assessed on this instrument class). The engine never states 3a: no rule
gives it, and the scale's owner calls it unfinished (2026-12-14).
"""

from __future__ import annotations

from typing import Any

from mascope_backend.api.new.peak_assignments.fluorine_facts import LOWCONF_EVIDENCE


#: The release of peaky's scale these codes and rules follow.
SCALE_RELEASE = "0.13.0"

#: Every code of the scale, best first. At levels 2 and 3 the order of the
#: letters ranks nothing; it sorts.
LEVEL_ORDER = (
    "1",
    "2a",
    "2b",
    "2c",
    "3a",
    "3b",
    "3c",
    "3d",
    "4a",
    "4b",
    "4c",
    "5a",
    "5b",
)

#: The codes the automatic rules may give: every code but those only a review
#: reaches (:data:`REVIEW_ONLY`).
RULE_LEVELS = ("2c", "3b", "3c", "4a", "4b", "4c", "5a", "5b")

#: The codes only a review reaches, on the evidence its sets name
#: (``claims``): an authentic standard, a reference spectrum, MS2 diagnostics,
#: an exchange count, a homologue series anchored on an identified member.
REVIEW_ONLY = ("1", "2a", "2b", "3a", "3d")

#: The codes no rule gives, with why: defined, never stated by the engine.
OFF_CODES = {
    "3a": "no grade 3a for now: the scale's owner calls it unfinished",
    "3d": "a homologous series: off, a ladder is a tag",
}

#: The two buckets: no level, and no claim of one.
REAGENT = "reagent"
NOT_ASSESSED = "NA"
BUCKETS = (REAGENT, NOT_ASSESSED)

#: The codes this server's engine states today: the rules' codes but 3b,
#: which needs MS2 facts no run records yet (MAS-942).
ENGINE_LEVELS = ("2c", "3c", "4a", "4b", "4c", "5a", "5b")

LEVEL_2C = "2c"
LEVEL_3B = "3b"
LEVEL_3C = "3c"
LEVEL_4A = "4a"
LEVEL_4B = "4b"
LEVEL_4C = "4c"
LEVEL_5A = "5a"
LEVEL_5B = "5b"

#: What each code means, in a few words a reader knows.
LEVEL_MEANING = {
    "1": "confirmed by an authentic standard in the same source and chemistry",
    "2a": "4a and a library spectrum match",
    "2b": "4a and MS2 diagnostic evidence that leaves one structure",
    "2c": "4a, and the formula permits a single structure, shown by enumeration",
    "3a": "data and a list agree: not a grade for now",
    "3b": "a class from the data on a 4a: an MS2 neutral loss",
    "3c": (
        "the split is pinned, and exactly one compound is known for the neutral "
        "formula in the reference lists, named by a list that may name it"
    ),
    "3d": "a homologous series: off",
    "4a": "the split is pinned, and a positive fact supports the formula",
    "4b": (
        "the neutral formula by exclusion: the ion is unique and the split "
        "pinned, with no positive fact"
    ),
    "4c": "the ion formula only: the split is open, or the channel reads the ion only",
    "5a": "a competitor ion is left in the calibrated window",
    "5b": "rejected by a check, or nothing could be enumerated or tested",
    REAGENT: "a reagent ion or reagent cluster, not levelled",
    NOT_ASSESSED: "not assessed on this instrument class",
}

#: The claims, what a level lets a reader say of the formula, and the two
#: buckets reported beside them.
CLAIM_IDENTIFIED = "identified"
CLAIM_NEUTRAL = "neutral"
CLAIM_ION = "ion"
CLAIM_TENTATIVE = "tentative"
CLAIM_REAGENT = "reagent"
CLAIM_NOT_ASSESSED = "not assessed"
CLAIMS = (CLAIM_IDENTIFIED, CLAIM_NEUTRAL, CLAIM_ION, CLAIM_TENTATIVE)
CLAIM_KEYS = (*CLAIMS, CLAIM_REAGENT, CLAIM_NOT_ASSESSED)

CLAIM_OF = {
    **dict.fromkeys(("1", "2a", "2b", "2c", "3a", "3c"), CLAIM_IDENTIFIED),
    **dict.fromkeys(("3b", "3d", "4a", "4b"), CLAIM_NEUTRAL),
    "4c": CLAIM_ION,
    **dict.fromkeys(("5a", "5b"), CLAIM_TENTATIVE),
    REAGENT: CLAIM_REAGENT,
    NOT_ASSESSED: CLAIM_NOT_ASSESSED,
}

#: Why a 4c row reads the ion formula only (``ion_only_why``): the kind, then
#: ``": "`` and its detail.
ION_ONLY_CHANNEL = "ion-only channel"
ION_ONLY_ACID_CLUSTER = "acid cluster"
ION_ONLY_RECORD = "record-made row"
ION_ONLY_REREAD = "batch-level re-read"
ION_ONLY_SPLIT_OPEN = "split open"
ION_ONLY_WHY = (
    ION_ONLY_CHANNEL,
    ION_ONLY_ACID_CLUSTER,
    ION_ONLY_RECORD,
    ION_ONLY_REREAD,
    ION_ONLY_SPLIT_OPEN,
)

#: The kinds of a positive fact (``fact_kind``), in the scale's order: an own
#: isotope line per element of the neutral (the ion family), then the facts
#: that show which neutral on which adduct made the ion (the split family).
#: ``tracking`` is retired (NH4 tracking is a tag, scale 0.12.1) and
#: ``other adduct`` and ``same-air`` and ``MS2 release`` are defined facts no
#: run records yet.
FACT_C13 = "13C"
FACT_C13_OPEN = "13C line in band (count not resolved)"
FACT_LABEL = "15N label"
FACT_ROUTE = "route"
FACT_KINDS = (
    FACT_C13,
    FACT_C13_OPEN,
    "34S",
    "37Cl",
    "81Br",
    "Si",
    "18O",
    "15N line",
    "2H",
    "other line",
    FACT_LABEL,
    "tracking",
    FACT_ROUTE,
    "same-air",
    "other adduct",
    "MS2 release",
)

#: The fact kind an own in-band line of each element of the neutral gives.
FACT_LINE_OF_ELEMENT = {
    "C": FACT_C13,
    "S": "34S",
    "Cl": "37Cl",
    "Br": "81Br",
    "Si": "Si",
    "O": "18O",
    "N": "15N line",
    "H": "2H",
}
FACT_OTHER_LINE = "other line"

#: The two families of a positive fact. Words only: no level reads them.
FAMILY_ION = "ion"
FAMILY_SPLIT = "split"
FACT_FAMILIES = (FAMILY_ION, FAMILY_SPLIT)
FACT_FAMILY = {
    **dict.fromkeys(FACT_KINDS[:10], FAMILY_ION),
    **dict.fromkeys(FACT_KINDS[10:], FAMILY_SPLIT),
}

#: The levels whose row names the facts of its 4a rung.
FACT_LEVELS = ("4a", "3c", "2c", "3b")

#: The closed list of why a row sits at 5b or under a ceiling, by the field
#: it goes in (peaky's ``levels/vocab.py``, the tokens the level reads).
REJECTED_BY = (
    "contradicted_carbon_count",
    "contradicted_required_line_absent",
    "contradicted_line_too_high",
    "contradicted_isotopologue_of_other",
    "contradicted_label_twin",
    "contradicted_own_line_a",
    "contradicted_own_line_b",
    "contradicted_own_line_c",
    "chemistry_rule",
)
UNTESTED = (
    "setter_not_found",
    "nothing_enumerable",
    "no_counts",
    "outside_enumerable_space",
)
CEILING_LOWCONF = "low_confidence"
CEILING_FLUORINE = "fluorine_ladder_incomplete"
CEILING_OFF_WINDOW = "off_axis_window"
CEILING_SILICON = "silicon_unresolved"
#: Mascope's own, no token of peaky's: its search commits no radical
#: (decision MAS-1987).
CEILING_RADICAL = "searched_radical"
CEILINGS = (
    CEILING_LOWCONF,
    CEILING_FLUORINE,
    "axis_extrapolated",
    CEILING_SILICON,
    CEILING_OFF_WINDOW,
    CEILING_RADICAL,
)

#: What each ceiling the rules give says of its row (§4, §1.3).
CEILING_TEXT = {
    CEILING_LOWCONF: (
        f"the evidence is under {LOWCONF_EVIDENCE:.2f} in every sample: not "
        f"established (5a ceiling; a sample at {LOWCONF_EVIDENCE:.2f} or above "
        "lifts it), not refuted"
    ),
    CEILING_FLUORINE: (
        "the fluorine count is unconfirmable in MS1 (19F has no isotope line): "
        "not established (5a ceiling), not refuted"
    ),
    CEILING_OFF_WINDOW: (
        "the committed reading's own mass lies outside its calibrated window on "
        "the TOF axis: not established (5a ceiling)"
    ),
    CEILING_SILICON: (
        "the silicon count is unconfirmable on a TOF, where 29Si and 30Si sit "
        "inside the 13C and 18O lines, and no siloxane chain evidences the "
        "family: not established (5a ceiling)"
    ),
    CEILING_RADICAL: (
        "a radical only the formula search names, in an ion with an odd "
        "electron: not established (5a ceiling; a reference list or the target "
        "library naming the formula lifts it), not refuted"
    ),
}


def is_level(value: Any) -> bool:
    """Whether a value is a code of the scale (:data:`LEVEL_ORDER`); a
    bucket is none."""
    return isinstance(value, str) and value in LEVEL_ORDER


def is_bucket(value: Any) -> bool:
    """Whether a value is one of the two buckets."""
    return isinstance(value, str) and value in BUCKETS


def is_stated(value: Any) -> bool:
    """Whether a value is what a row's level column may hold: a code of the
    scale or a bucket."""
    return is_level(value) or is_bucket(value)


def claim_of(level: Any) -> str:
    """The claim a level lets a reader make: a function of the level alone.
    A bucket reads its own claim; no level, and anything the scale does not
    name, reads tentative."""
    return (
        CLAIM_OF.get(level, CLAIM_TENTATIVE)
        if isinstance(level, str)
        else (CLAIM_TENTATIVE)
    )


def number_of(level: Any) -> int | None:
    """A code's number, 1 to 5; None for a bucket, no level and anything the
    scale does not name."""
    return int(level[0]) if is_level(level) else None


def ion_only_why_text(kind: str, detail: str = "") -> str:
    """The ``ion_only_why`` cell: the kind, then ``": "`` and its detail.

    :raises ValueError: On a kind the scale does not name.
    """
    if kind not in ION_ONLY_WHY:
        raise ValueError(f"ion_only_why kind {kind!r} is not one of {ION_ONLY_WHY}")
    return f"{kind}: {detail}" if detail else kind


def _known_kinds(kinds) -> set[str]:
    found = set(kinds or ())
    unknown = found - set(FACT_KINDS)
    if unknown:
        raise ValueError(f"fact kind(s) {sorted(unknown)} not in FACT_KINDS")
    return found


def fact_kind_text(kinds) -> str:
    """The ``fact_kind`` cell of a set of fact kinds: each family, then its
    kinds in the scale's order, ``ion: 13C, 34S | split: 15N label``; empty
    for none."""
    found = _known_kinds(kinds)
    parts = []
    for family in FACT_FAMILIES:
        held = [k for k in FACT_KINDS if k in found and FACT_FAMILY[k] == family]
        if held:
            parts.append(f"{family}: " + ", ".join(held))
    return " | ".join(parts)


def fact_family_text(kinds) -> str:
    """The ``fact_family`` cell of a set of fact kinds: ``ion``, ``split`` or
    ``ion|split``; empty for none."""
    found = _known_kinds(kinds)
    return "|".join(
        family
        for family in FACT_FAMILIES
        if any(FACT_FAMILY[k] == family for k in found)
    )


def fact_kinds_of(cell: Any) -> set[str]:
    """The fact kinds a ``fact_kind`` cell names (:func:`fact_kind_text`
    read back); empty for none."""
    if not isinstance(cell, str) or not cell.strip():
        return set()
    found = set()
    for part in cell.split("|"):
        part = part.strip()
        for family in FACT_FAMILIES:
            if part.startswith(f"{family}: "):
                part = part[len(family) + 2 :]
        found |= {kind.strip() for kind in part.split(", ") if kind.strip()}
    return _known_kinds(found)


__all__ = [
    "BUCKETS",
    "CEILINGS",
    "CEILING_TEXT",
    "CLAIMS",
    "CLAIM_KEYS",
    "CLAIM_OF",
    "ENGINE_LEVELS",
    "FACT_FAMILY",
    "FACT_KINDS",
    "FACT_LEVELS",
    "ION_ONLY_WHY",
    "LEVEL_MEANING",
    "LEVEL_ORDER",
    "NOT_ASSESSED",
    "OFF_CODES",
    "REAGENT",
    "REJECTED_BY",
    "REVIEW_ONLY",
    "RULE_LEVELS",
    "SCALE_RELEASE",
    "UNTESTED",
    "claim_of",
    "fact_family_text",
    "fact_kind_text",
    "fact_kinds_of",
    "ion_only_why_text",
    "is_bucket",
    "is_level",
    "is_stated",
    "number_of",
]
