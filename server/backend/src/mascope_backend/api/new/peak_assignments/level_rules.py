"""The identification level's rules: peaky's, read from the facts a run records.

Decision 40 (MAS-1633) takes the level's scale and the rules that derive each
letter from peaky, as its contract states them (peaky's
``docs/EVIDENCE_LEVELS.md`` at the hand-over's tag ``v0.11.0b1``, scale
0.13.0); Mascope writes its own code for them, and no peaky code moves. The
codes are ``level_scale``'s. This module holds the rules and nothing else, in
one place with one version (:data:`RULES_VERSION`), apart from the facts they
read: its input is :class:`PairFacts`, what the facts modules recorded of one
pooled pair, and the readers that build it from a run's records are
``level_inputs``. A rule that changes bumps the version, and the stored levels
are derived again from the stored facts (``relevel``), never by a new run.

**The unit** is a pooled (neutral, adduct) pair of one source: one sample's
committed monoisotopic row (one file alone, every file-count minimum 1), or a
batch peak's reading pooled over its members (every minimum 3).

**The order.** Each pair takes the first outcome that applies (§1):

1. ``NA``: the source is not assessed on its instrument class (§1.2).
2. No level: the source has no calibrated window to enumerate competitors in.
3. ``reagent``: the neutral is made of the reagent's own molecules alone, on
   a reagent channel (§4).
4. ``5b``: a batch veto (rules C, REQ, HIGH, SAT, WD, the label twin's), the
   committed reading contradicted by its own lines (tests a, b, c), or a
   setter of implausible chemistry (decision MAS-1710: the plausibility
   floor, the oxygen lattice, the oxygen-free cluster, a carbon-free neutral,
   the mass gate past z 6, a refuted fluorine ladder); or nothing could be
   enumerated or tested (§4).
5. ``5a``: a competitor ion left in the calibrated window after the isotope
   tests and the series exclusion (§5); or a 5a ceiling over whatever the
   facts give below it: every sample's evidence under 0.80 (lowconf, MAS-1710
   2A, MAS-1937), unconfirmed fluorine or an incomplete CF2 ladder, and on a
   TOF a reading off its window or silicon off its chain (§4, §1.3).
6. ``4c``: an ion-only channel, an acid cluster or a record-made row; or the
   split left open (§6, §8).
7. ``2c``: a 4a whose neutral formula permits one structure (§7.2).
8. ``3c``: a pinned split whose neutral formula has exactly one compound in
   the name universe, named by a lifting source (§7); not where the pair is
   one of four or more members of a CH2 series (``series_name_hold``), and on
   a TOF only with a positive fact (``tof_3c_base`` 4a). While a source the
   universe's roles require is missing from the build, the formula is not
   evaluated and no row reads 3c.
9. ``4a``: the split pinned and a positive fact (§8): an own in-band isotope
   line of an element the neutral carries, rule C's batch 13C reading, the
   15N label, or two routes co-varying above the run's bar. Under
   ``label_alone_4b`` (on in the hand-over's final run) the label alone is no
   fact.
10. ``4b``: the split pinned, no positive fact.

The engine never states 3a, nor 3b (no MS2 facts are recorded yet), nor any
code only a review reaches (``level_scale.REVIEW_ONLY``).

**The split** (§6.4), the first rule that decides: no ion composition or an
ion-only channel, open; the 15N label, pinned (no label veto, the twin not
alien, a neutral that carries no label itself), or open where the ion carries
the label on an unlabelled channel; the amine gate on a positive run with
``[M+NH4]+`` in the grid (§6.5); one plausible decomposition, the committed
one, pinned; else open. Plausible is asked in the level's space
(``level_inputs.split_space``), the one the competitors are counted in and
not the search grid: on a bromide run X through ``[M+Br]-`` is X + HBr
through ``[M-H]-`` as well, and the split is open. A reading outside only the
context's windows is out, which the split's text discloses, but for the X +
reagent isobar of a reagent cluster, which opens it (§6.3).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.fluorine_facts import LOWCONF_EVIDENCE
from mascope_tools.composition import decompositions, formula_shape
from mascope_tools.composition.decompositions import VALENCE_TESTS, same_channel
from mascope_tools.composition.heuristic_filter import (
    formula_plausibility,
    oxygen_free_cluster,
)
from mascope_tools.composition.implausibility import (
    CARBON_FREE,
    OXYGEN_LATTICE,
    implausible_signatures,
)
from mascope_tools.composition.series_chain import NAME_HOLD_MIN_MEMBERS
from mascope_tools.composition.utils import parse_composition


#: The rules' version, recorded beside every level it stated. 9 (MAS-1634):
#: peaky's scale and rules (scale 0.13.0), read from the facts a run records.
#: 10 (MAS-1937): the lowconf bar (``fluorine_facts.LOWCONF_EVIDENCE``) at
#: peaky's Low/Good boundary, 0.80, where 9 read Mascope's candidate band; and
#: the split asked in the level's space, where 9 asked it in the search grid.
#: Up to 8 the level was Mascope's own derivation (rivals on the measured
#: shortlist, the split from the cross-channel pass), on letters that are not
#: the same letters for the same evidence: such a level is re-derived from its
#: run's facts, or the run is marked for a re-run, never relabelled.
RULES_VERSION = 10

#: The mass gate's z past which a reading is an off-calibration residual fit,
#: a 5b setter (MAS-1710).
OFF_CALIBRATION_Z = 6.0

#: How many structures 2c allows: one, by enumeration (§7.2).
SINGLE_STRUCTURE = 1


@dataclass(frozen=True)
class Options:
    """The level options (§7.0), at the values of the hand-over's final run
    (MAS-1639: five differ from peaky's code defaults). The HC0 options open
    nothing (an in-run table's gate passes on no run of this release), the
    rescue guard meets no rescued lead (the final run's list roles are
    ``off``), and ``rule`` is ``universe``; none is an input here."""

    label_alone_4b: bool = True
    cluster_partner: bool = True
    cluster_partner_min_r: float = 0.9
    cluster_partner_min_points: int = 30
    tof_3c_base: str = scale.LEVEL_4A
    series_name_hold: bool = True

    def record(self) -> dict:
        """The options as a run records them beside its levels."""
        return {
            "label_alone_4b": "on" if self.label_alone_4b else "off",
            "cluster_partner": "on" if self.cluster_partner else "off",
            "cluster_partner_min_r": self.cluster_partner_min_r,
            "cluster_partner_min_points": self.cluster_partner_min_points,
            "cluster_partner_r": "cm",
            "tof_3c_base": self.tof_3c_base,
            "series_name_hold": "on" if self.series_name_hold else "off",
            "rule": "universe",
        }


#: The options the hand-over's final run declares.
FINAL_RUN = Options()


# --- the inputs -------------------------------------------------------------------


@dataclass(frozen=True)
class Veto:
    """A batch check that refutes the reading (§3.2): rule C, REQ, HIGH, SAT
    or WD (``iso_veto``), or the label twin's (``K``, ``label_veto``)."""

    check: str
    note: str = ""


@dataclass(frozen=True)
class Competitor:
    """A competitor ion in the pair's calibrated window (§5.2).

    :ivar name: How it reads, ``<neutral> <adduct>``, or for an isotope-line
        competitor ``<label> line of <neutral> <adduct>``.
    :ivar ion: Its ion formula, where it has one.
    :ivar counted: False where only the shadow space proposes it: listed,
        never a competitor.
    :ivar excluded_by: The test that put it out, or None: ``a``, ``b``,
        ``c`` or ``k`` (§5.3), ``series`` (§5.4).
    :ivar series_testable: Whether the series exclusion may test it: never
        an isotope-line competitor.
    """

    name: str
    ion: Optional[str] = None
    counted: bool = True
    excluded_by: Optional[str] = None
    series_testable: bool = True


@dataclass(frozen=True)
class Reading:
    """One decomposition of the committed ion over the split's grid (§6).

    :ivar neutral: The neutral the channel leaves of the ion.
    :ivar adduct: The channel.
    :ivar committed: Whether it is the committed reading.
    :ivar plausible: Whether it passes the tests of a plausible decomposition
        in the level's space (§6.2), the context's windows apart.
    :ivar outside: The context windows it lies outside (§6.3).
    :ivar isobar: Its reagent molecule where it is the X + reagent isobar of
        the committed cluster, whatever keeps it out.
    :ivar fails: The first test it fails, where it is not plausible.
    """

    neutral: str
    adduct: str
    committed: bool = False
    plausible: bool = True
    outside: tuple[str, ...] = ()
    isobar: Optional[str] = None
    fails: Optional[str] = None

    @property
    def text(self) -> str:
        return f"{self.neutral} {self.adduct}"


@dataclass(frozen=True)
class AmineCall:
    """The amine gate's decision on one ``[M+NH4]+`` reading Y of the ion
    (§6.5), as the gate's own order reads its recorded inputs.

    :ivar neutral: Y.
    :ivar kept: Whether the gate keeps the NH4 reading.
    :ivar pins: Whether its keep pins the split: Si, a protected Y, or an
        amine Y + NH3 that is valence-impossible; never tracking (a tag since
        scale 0.12.1) nor the default.
    :ivar how: What decided it, in words.
    :ivar admissible: For a committed ``[M+H]+``: whether Y has a uronium
        adduct ion in the run (the NH4 admissibility rule); None elsewhere.
    :ivar tracks: Whether the NH4 trace tracks its parent (the tag).
    """

    neutral: str
    kept: bool
    pins: bool = False
    how: str = ""
    admissible: Optional[bool] = None
    tracks: bool = False


@dataclass(frozen=True)
class Universe:
    """The name universe's verdict on the neutral formula (§7.0; MAS-1706).

    :ivar evaluable: Whether the rule could be evaluated: every source the
        roles require covers the formula.
    :ivar n: The compounds counted for it, the R2 extra included.
    :ivar lift: Whether exactly one compound is counted and a lifting source
        gives it a showable name.
    :ivar name: That compound's name.
    :ivar why: Why it was not evaluated, or the verdict in words.
    """

    evaluable: bool = False
    n: Optional[int] = None
    lift: bool = False
    name: Optional[str] = None
    why: str = ""


@dataclass(frozen=True)
class PairFacts:
    """What the facts modules recorded of one pooled pair, in the contract's
    terms (``level_inputs`` reads them off a run's records).

    :ivar neutral: The committed neutral formula.
    :ivar adduct: The committed channel's notation.
    :ivar ion: The ion formula.
    :ivar polarity: ``negative`` or ``positive``.
    :ivar uronium: Whether the reagent is uronium, whose own channel
        ``[M+NH4]+`` is.
    :ivar labelled: Whether the reagent is labelled (15N nitrate).
    :ivar instrument: The source's instrument class, ``orbitrap`` or ``tof``.
    :ivar not_assessed: Why the source is not assessed (``NA``), or empty.
    :ivar no_window: Why the source has no calibrated window (no level), or
        empty.
    :ivar vetoes: The batch's vetoes of the reading.
    :ivar contradicted: The committed reading's own-line tests that refute
        it: ``(test, note)`` per test ``a``, ``b``, ``c``.
    :ivar plausibility: The reading's stored plausibility, or None.
    :ivar mass_z: The largest absolute mass z over the pair's files, or None.
    :ivar refuted_ladder: What refutes its CF2 ladder, or empty.
    :ivar exempt: Whether a list names the formula (``formula_shape.exempt``
        spares a named formula the shape setters).
    :ivar nox_skeleton: Whether the run reads organonitrate skeletons, which
        the shape signatures read too (``profiles.nox_skeleton_applies``).
    :ivar lowconf: Whether every file's evidence is under 0.80
        (``fluorine_facts.LOWCONF_EVIDENCE``).
    :ivar fluorine_unconfirmed: F 4 or more with no own heavy line that
        confirms it, in any file.
    :ivar f_ladder_lift: A CF2 ladder that lifts the refusal and is not full.
    :ivar tof_off_window: The committed reading's own ion outside the TOF
        axis's window.
    :ivar tof_silicon: A TOF silicon reading off any siloxane chain.
    :ivar untestable: Why nothing could be enumerated or tested
        (``nothing_enumerable``, ``no_counts``, ``outside_enumerable_space``),
        or empty.
    :ivar competitors: The competitors in the window.
    :ivar ion_only: The ion-only kind (``level_scale.ION_ONLY_*``), or empty.
    :ivar readings: The decompositions of the ion; None where none was
        recorded.
    :ivar locked: The plausible readings only a locked side channel gives.
    :ivar own_line: What its own 37Cl or 81Br line did to open its halogen for
        it alone (§7.0), or empty.
    :ivar label_ion: The ion carries the reagent's labelled atom.
    :ivar label_channel: The committed channel carries it.
    :ivar label_neutral: The committed neutral carries it itself.
    :ivar label_refused: A label veto or the alien set names the pair.
    :ivar amine: The amine gate's calls on the ion's ``[M+NH4]+`` readings,
        on a positive run with ``[M+NH4]+`` in the grid; None elsewhere.
    :ivar lines: The elements of the neutral an own in-band isotope line
        gives (C by the series line test or the 13C gate).
    :ivar line_texts: The lines that gave each element, for the record.
    :ivar c13_exact: Whether the 13C fact admits the formula's count alone.
    :ivar rule_c: Rule C's batch 13C fact, where it holds: its text.
    :ivar rule_c_exact: Whether rule C's range admits the count alone.
    :ivar route: The route fact, where it holds: its text.
    :ivar structures: How many structures the neutral formula permits, or
        None where it was not enumerated.
    :ivar universe: The name universe's verdict, or None where none was
        recorded.
    :ivar ch2_series: The members of its CH2 series, itself included.
    :ivar n_files: The files the pair pools.
    """

    neutral: str
    adduct: str
    ion: Optional[str] = None
    polarity: str = "negative"
    uronium: bool = False
    labelled: bool = False
    instrument: str = "orbitrap"
    not_assessed: str = ""
    no_window: str = ""
    vetoes: tuple[Veto, ...] = ()
    contradicted: tuple[tuple[str, str], ...] = ()
    plausibility: Optional[float] = None
    mass_z: Optional[float] = None
    refuted_ladder: str = ""
    exempt: bool = False
    nox_skeleton: bool = False
    lowconf: bool = False
    fluorine_unconfirmed: bool = False
    f_ladder_lift: bool = False
    tof_off_window: bool = False
    tof_silicon: bool = False
    untestable: str = ""
    competitors: tuple[Competitor, ...] = ()
    ion_only: str = ""
    readings: Optional[tuple[Reading, ...]] = None
    locked: tuple[Reading, ...] = ()
    own_line: str = ""
    label_ion: bool = False
    label_channel: bool = False
    label_neutral: bool = False
    label_refused: bool = False
    amine: Optional[tuple[AmineCall, ...]] = None
    lines: frozenset[str] = frozenset()
    line_texts: Mapping[str, str] = field(default_factory=dict)
    c13_exact: Optional[bool] = None
    rule_c: str = ""
    rule_c_exact: Optional[bool] = None
    route: str = ""
    structures: Optional[int] = None
    universe: Optional[Universe] = None
    ch2_series: int = 1
    n_files: int = 1

    @property
    def tof(self) -> bool:
        return self.instrument == "tof"

    @property
    def text(self) -> str:
        return f"{self.neutral} {self.adduct}"


# --- the outcome ------------------------------------------------------------------


@dataclass(frozen=True)
class Split:
    """The split's outcome (§6.4): pinned or open, how, and what it reads."""

    pinned: bool
    how: str
    label_pin: bool = False
    #: The readings left live, the committed one among them where it is.
    live: tuple[Reading, ...] = ()
    #: The readings only the context's windows keep out, disclosed.
    window_only: tuple[Reading, ...] = ()
    #: The X + reagent isobars kept live over the window.
    isobars: tuple[Reading, ...] = ()
    #: The tag the amine gate's decision carries, where it decided.
    amine_tag: str = ""


@dataclass(frozen=True)
class Level:
    """The level a pair reads, with every column its record carries."""

    level: Optional[str]
    evidence: str
    lift: str
    claim: str
    competitors_left: tuple[str, ...] = ()
    not_counted: tuple[str, ...] = ()
    rejected_by: tuple[str, ...] = ()
    rejected_note: tuple[str, ...] = ()
    untested: tuple[str, ...] = ()
    ceilings: tuple[str, ...] = ()
    split: Optional[Split] = None
    positive_fact: str = ""
    fact_kinds: frozenset[str] = frozenset()
    ion_only_why: str = ""
    rule_3c_why: str = ""
    rung_base: Optional[str] = None
    rungs: tuple[tuple[str, str], ...] = ()
    tags: tuple[str, ...] = ()

    @property
    def fact_kind(self) -> str:
        return (
            scale.fact_kind_text(self.fact_kinds)
            if self.level in scale.FACT_LEVELS
            else ""
        )

    @property
    def fact_family(self) -> str:
        return (
            scale.fact_family_text(self.fact_kinds)
            if self.level in scale.FACT_LEVELS
            else ""
        )

    def record(self) -> dict:
        """The record a row's ``provenance.identification_level`` holds."""
        out: dict[str, Any] = {
            "level": self.level,
            "claim": self.claim,
            "evidence": self.evidence,
            "lift": self.lift,
            "rules_version": RULES_VERSION,
            "scale": f"peaky {scale.SCALE_RELEASE}",
            "ion_only_why": self.ion_only_why,
            "fact_kind": self.fact_kind,
            "fact_family": self.fact_family,
            "competitors_left": list(self.competitors_left),
        }
        optional = {
            "not_counted": list(self.not_counted),
            "rejected_by": list(self.rejected_by),
            "rejected_note": list(self.rejected_note),
            "untested": list(self.untested),
            "ceilings": list(self.ceilings),
            "positive_fact": self.positive_fact,
            "rule_3c_why": self.rule_3c_why,
            "rung_base": self.rung_base,
            "rungs": [f"{rung}: {kind}" for rung, kind in self.rungs],
            "tags": list(self.tags),
        }
        out.update({key: value for key, value in optional.items() if value})
        if self.split is not None:
            out["split"] = {"pinned": self.split.pinned, "how": self.split.how}
        return out


# --- step 0: sort out -------------------------------------------------------------

#: The reagent's own molecules (§4), by polarity: the nitrate and bromide
#: reagents' (negative) and the uronium reagent's (positive).
REAGENT_MOLECULES = {
    "negative": {
        "HNO3": {"H": 1, "N": 1, "O": 3},
        "H^NO3": {"H": 1, "^N": 1, "O": 3},
        "HBr": {"H": 1, "Br": 1},
        "H2O": {"H": 2, "O": 1},
    },
    "positive": {
        "urea": {"C": 1, "H": 4, "N": 2, "O": 1},
        "NH3": {"N": 1, "H": 3},
        "H2O": {"H": 2, "O": 1},
    },
}

#: The reagent channels a reagent-made neutral is read on (§4).
REAGENT_CHANNELS = {
    "negative": ("[M-H]-", "[M+NO3]-", "[M+^NO3]-", "[M+Br]-"),
    "positive": ("[M+H]+", "[M+CH4N2O+H]+", "[M+NH4]+"),
}

#: The cluster channels, on which water alone is a reagent neutral too.
CLUSTER_CHANNELS = (
    "[M+NO3]-",
    "[M+^NO3]-",
    "[M+Br]-",
    "[M+CH4N2O+H]+",
    "[M+NH4]+",
)


def _counts(formula: Optional[str]) -> Optional[dict[str, int]]:
    """A formula's element counts, a labelled atom under its own key
    (``^N``); None where it cannot be read."""
    if not formula:
        return None
    try:
        counts = parse_composition(str(formula).replace("[15N]", "^N"))
    except Exception:  # noqa: BLE001 - a formula nothing reads has no counts
        return None
    return {str(k): int(v) for k, v in dict(counts).items() if int(v)}


def _on(adduct: str, channels: Sequence[str]) -> bool:
    return any(same_channel(adduct, channel) for channel in channels)


def reagent_identity(neutral: str, adduct: str, polarity: str) -> str:
    """The reagent molecules a neutral is made of alone, on a reagent channel
    (``HNO3``, ``urea + H2O``); empty otherwise (§4). Water alone only on a
    cluster channel, at least one molecule that is not water elsewhere."""
    if polarity not in REAGENT_CHANNELS or not _on(adduct, REAGENT_CHANNELS[polarity]):
        return ""
    counts = _counts(neutral)
    if not counts:
        return ""
    if polarity == "negative":
        if set(counts) - {"H", "N", "^N", "O", "Br"}:
            return ""
        n14, n15, br = counts.get("N", 0), counts.get("^N", 0), counts.get("Br", 0)
        water = counts.get("O", 0) - 3 * (n14 + n15)
        if water < 0 or counts.get("H", 0) != n14 + n15 + br + 2 * water:
            return ""
        parts = [(n14, "HNO3"), (n15, "H^NO3"), (br, "HBr"), (water, "H2O")]
        main = n14 + n15 + br
    else:
        if set(counts) - {"C", "H", "N", "O"}:
            return ""
        urea = counts.get("C", 0)
        nh3 = counts.get("N", 0) - 2 * urea
        water = counts.get("O", 0) - urea
        if nh3 < 0 or water < 0 or counts.get("H", 0) != 4 * urea + 3 * nh3 + 2 * water:
            return ""
        parts = [(urea, "urea"), (nh3, "NH3"), (water, "H2O")]
        main = urea + nh3
    if main == 0 and not (water > 0 and _on(adduct, CLUSTER_CHANNELS)):
        return ""
    return " + ".join(f"{n}{name}" if n > 1 else name for n, name in parts if n)


#: The 5b setters of implausible chemistry (decision MAS-1710), each the
#: words its token's note reads.
SETTER_FLOOR = "plausibility floor"
SETTER_LATTICE = "oxygen lattice"
SETTER_OXYGEN_FREE = "oxygen-free cluster"
SETTER_CARBON_FREE = "carbon-free"
SETTER_OFF_CALIBRATION = "off-calibration residual fit"
SETTER_LADDER = "refuted fluorine ladder"
SETTER_WORDS = {OXYGEN_LATTICE: SETTER_LATTICE, CARBON_FREE: SETTER_CARBON_FREE}


def setters_of(facts: PairFacts) -> list[str]:
    """The 5b setters that name the pair, each asked of its formula, its
    channel, its mass z and its CF2 ladder, never of a tier's reasons
    (decision MAS-1710; the same tests ``level_competitors.setters_of`` asks
    for the level space's "Assigned"). A shape setter of the compound's
    composition (the oxygen lattice, a carbon-free formula) spares a formula
    a list names, as ``formula_shape.exempt`` asks it; the oxygen-free
    cluster is a rule of the ion, the mass z and a refuted ladder tests of
    the spectrum, which spare no reading. ``odd_electron``,
    ``polyhalide_cluster``, ``context_prior`` and ``nox_skeleton`` set no
    level."""
    found: list[str] = []
    formula = facts.neutral
    plausibility = facts.plausibility
    if plausibility is None:
        plausibility = float(formula_plausibility(formula))
    if plausibility < formula_shape.PLAUSIBILITY_FLOOR:
        found.append(SETTER_FLOOR)
    for signature in implausible_signatures(formula, facts.nox_skeleton):
        if signature in (OXYGEN_LATTICE, CARBON_FREE) and not formula_shape.exempt(
            signature, list_named=facts.exempt
        ):
            found.append(SETTER_WORDS[signature])
    if oxygen_free_cluster(formula, facts.adduct) and not formula_shape.exempt(
        "oxygen_free_cluster", list_named=facts.exempt
    ):
        found.append(SETTER_OXYGEN_FREE)
    if facts.mass_z is not None and abs(facts.mass_z) > OFF_CALIBRATION_Z:
        found.append(SETTER_OFF_CALIBRATION)
    if facts.refuted_ladder:
        found.append(SETTER_LADDER)
    return found


#: The token each batch check gives in ``rejected_by`` (§2.7).
VETO_TOKEN = {
    "C": "contradicted_carbon_count",
    "REQ": "contradicted_required_line_absent",
    "HIGH": "contradicted_line_too_high",
    "SAT": "contradicted_isotopologue_of_other",
    "WD": "contradicted_isotopologue_of_other",
    "K": "contradicted_label_twin",
}

#: The ceilings' tokens and texts (§4, §1.3).
CEILING_LOWCONF = "low_confidence"
CEILING_FLUORINE = "fluorine_ladder_incomplete"
CEILING_OFF_WINDOW = "off_axis_window"
CEILING_SILICON = "silicon_unresolved"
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
}


def _rejections(facts: PairFacts) -> tuple[list[str], list[str], list[str]]:
    """What rejects the pair (5b): its tokens, their notes and the reasons in
    words, in peaky's order (``why_codes_of``: the vetoes, the chemistry rule,
    the own lines' tests), each token once with its first note (``_once``)."""
    found: list[tuple[str, str, str]] = []
    for veto in facts.vetoes:
        if (token := VETO_TOKEN.get(veto.check)) is not None:
            word = "label twin" if veto.check == "K" else f"check {veto.check}"
            found.append(
                (token, veto.note or veto.check, f"the batch's {word}: {veto.note}")
            )
    if setters := setters_of(facts):
        named = " & ".join(setters)
        found.append(("chemistry_rule", named, f"implausible chemistry: {named}"))
    for test, note in facts.contradicted:
        words = f"its own lines, test ({test}): {note}"
        found.append((f"contradicted_own_line_{test}", note, words))
    once = {}
    for entry in found:
        once.setdefault(entry[0], entry)
    return (
        [e[0] for e in once.values()],
        [e[1] for e in once.values()],
        [e[2] for e in once.values()],
    )


def _ceilings(facts: PairFacts) -> list[str]:
    """The 5a ceilings in force (§4, §1.3), in the order their texts are
    given."""
    found = []
    if facts.fluorine_unconfirmed or facts.f_ladder_lift:
        found.append(CEILING_FLUORINE)
    if facts.tof and facts.tof_off_window:
        found.append(CEILING_OFF_WINDOW)
    if facts.tof and facts.tof_silicon:
        found.append(CEILING_SILICON)
    if facts.lowconf:
        found.append(CEILING_LOWCONF)
    return found


# --- step 1: the ion --------------------------------------------------------------


def competitors_left(
    facts: PairFacts, series_out: frozenset[str] = frozenset()
) -> tuple[list[str], list[str]]:
    """The competitors left in the window, and those only the shadow space
    proposes (listed, never counted, §5.2).

    :param series_out: The competitors the series exclusion puts out (§5.4),
        by name; an isotope-line competitor is never series-testable.
    """
    left, shadow = [], []
    for competitor in facts.competitors:
        if not competitor.counted:
            shadow.append(competitor.name)
            continue
        if competitor.excluded_by:
            continue
        if competitor.series_testable and competitor.name in series_out:
            continue
        left.append(competitor.name)
    return left, shadow


# --- step 2: the split ------------------------------------------------------------


def _carries(formula: str, element: str) -> bool:
    return (_counts(formula) or {}).get(element, 0) > 0


def _dtext(readings: Sequence[Reading], k: int = 5) -> str:
    shown = "; ".join(reading.text for reading in readings[:k])
    more = len(readings) - k
    return shown + (f" (+{more} more)" if more > 0 else "")


def _isobar_stays(reading: Reading, *, tof: bool) -> bool:
    """Whether an X + reagent isobar stays a reading of the split though the
    space keeps it out: over the context's windows (§6.3), and on a TOF over
    any rule but a valence test (§1.3)."""
    if not reading.isobar:
        return False
    if reading.plausible:
        return bool(reading.outside)
    return tof and reading.fails not in VALENCE_TESTS


def pin(facts: PairFacts) -> Split:
    """Whether the committed split is the only plausible one (§6.4): the
    first rule that decides wins."""
    if facts.ion is None and facts.readings is None:
        return Split(False, "no ion composition")
    if facts.ion_only:
        return Split(False, "ion-only channel (process open)")
    readings = facts.readings
    if readings is None:
        return Split(False, "the decompositions of the ion were not recorded")
    own = next((reading for reading in readings if reading.committed), None)
    # A radical is no plausible neutral, and neither the label nor the amine
    # gate pins one: 4c at most (decision MAS-1710, 3A).
    radical = own is not None and own.fails == decompositions.TEST_ODD_ELECTRON
    plausible = [r for r in readings if r.plausible and r.neutral]
    # The space's own readings. One outside the context's windows is none of
    # them, the committed one no more than another (§6.2).
    live = [r for r in plausible if not r.outside]
    outside = [r for r in plausible if r.outside]
    # The 15N label (rule 2): the ion carries the reagent's labelled atom on a
    # labelled channel, no label veto, the twin not alien, and a committed
    # neutral that carries no label itself.
    if facts.labelled and facts.label_ion:
        unpinned = facts.label_refused or facts.label_neutral or radical
        if facts.label_channel and not unpinned:
            return Split(
                True, "label (the ion carries the reagent's 15N)", label_pin=True
            )
        if not facts.label_channel:
            on_label = [r for r in live if "^" in r.adduct or "15N" in r.adduct]
            return Split(
                False,
                "label points to the cluster reading: " + _dtext(on_label, 3)
                if on_label
                else "the ion carries the label but no plausible cluster reading",
            )
    amine_tag = ""
    note = ""
    if facts.amine is not None:
        decided = _amine(facts, live)
        if decided is not None and not (radical and decided.pinned):
            return decided
        live, note, amine_tag = _amine_filter(facts, live)
        outside = _amine_filter(facts, outside)[0]
    isobars = tuple(r for r in readings if _isobar_stays(r, tof=facts.tof))
    window_only = tuple(r for r in outside if r not in isobars)
    live = live + list(isobars)
    suffix = "".join(f" [{said}]" for said in (facts.own_line, note) if said)
    if isobars:
        over = "context window" if all(r.plausible for r in isobars) else "space"
        suffix += (
            f" [X+reagent isobar admitted over the {over}: "
            + "; ".join(f"{r.text} (X+{r.isobar})" for r in isobars)
            + "]"
        )
    committed_live = any(r.committed for r in live)
    if len(live) == 1 and committed_live:
        if window_only:
            suffix += (
                " [pinned only by the context window: " + _dtext(window_only, 3) + "]"
            )
        if facts.locked:
            names = "; ".join(r.text for r in facts.locked[:3])
            suffix += f"; side channels locked (they would open it: {names})"
        return Split(
            True,
            "only decomposition" + suffix,
            live=tuple(live),
            window_only=window_only,
            isobars=isobars,
            amine_tag=amine_tag,
        )
    if not committed_live:
        why = "not plausible"
        if own is not None and (own.fails or own.outside):
            why = own.fails or f"outside the context's {', '.join(own.outside)}"
        return Split(
            False,
            f"committed neutral not plausible ({why}); {len(live)} plausible"
            + (f": {_dtext(live, 4)}" if live else "")
            + suffix,
            live=tuple(live),
            amine_tag=amine_tag,
        )
    return Split(
        False,
        f"{len(live)} decompositions: " + _dtext(live) + suffix,
        live=tuple(live),
        window_only=window_only,
        isobars=isobars,
        amine_tag=amine_tag,
    )


def _is_nh4(adduct: str) -> bool:
    return same_channel(adduct, "[M+NH4]+")


def _is_mh(adduct: str) -> bool:
    return same_channel(adduct, "[M+H]+")


def _amine(facts: PairFacts, live: list[Reading]) -> Optional[Split]:
    """The amine gate's decision where it decides the split alone (§6.5): a
    committed ``[M+NH4]+``, and a committed ``[M+H]+`` with an admissible NH4
    reading; None where the usual rules decide."""
    calls = {call.neutral: call for call in facts.amine or ()}
    if _is_nh4(facts.adduct):
        call = calls.get(facts.neutral)
        if call is None:
            return None
        if call.kept and call.pins:
            return Split(True, f"NH4 adduct kept by the amine gate: {call.how}")
        if call.kept:
            return Split(
                False,
                f"NH4 adduct reading kept, split open ({call.how})",
                amine_tag="NH4 adduct tracks its parent" if call.tracks else "",
            )
        return Split(False, f"amine default (NH4 reading unconfirmed: {call.how})")
    if not _is_mh(facts.adduct):
        return None
    nh4 = [
        (r, calls.get(r.neutral))
        for r in live
        if _is_nh4(r.adduct) and calls.get(r.neutral) is not None
    ]
    admissible = [(r, c) for r, c in nh4 if c.admissible is not False]
    if not admissible:
        return None
    kept = [(r, c) for r, c in admissible if c.kept]
    if kept:
        return Split(
            False,
            "NH4 reading kept by the amine gate: "
            + "; ".join(f"{r.text} ({c.how})" for r, c in kept)
            + " -- the committed [M+H]+ (amine) reading is contested",
        )
    return Split(
        False,
        "amine default (NH4 reading unconfirmed: "
        + "; ".join(f"{r.text} -- {c.how}" for r, c in admissible)
        + ")",
    )


def _amine_filter(
    facts: PairFacts, live: list[Reading]
) -> tuple[list[Reading], str, str]:
    """The NH4 readings the gate drops, and those the admissibility rule
    removes, leave the set (§6.5): the live readings left, the note, and the
    tag."""
    calls = {call.neutral: call for call in facts.amine or ()}
    kept_live: list[Reading] = []
    dropped, inadmissible = [], []
    for reading in live:
        call = calls.get(reading.neutral) if _is_nh4(reading.adduct) else None
        if call is None:
            kept_live.append(reading)
        elif call.admissible is False:
            inadmissible.append(reading)
        elif not call.kept:
            dropped.append(reading)
        else:
            kept_live.append(reading)
    parts = []
    if inadmissible:
        parts.append(
            "NH4 reading inadmissible: no uronium adduct of Y ("
            + "; ".join(r.text for r in inadmissible)
            + ")"
        )
    if dropped:
        parts.append(
            "NH4 reading not kept by the amine gate: "
            + "; ".join(r.text for r in dropped)
        )
    tag = "NH4 reading inadmissible" if inadmissible else ""
    return kept_live, "; ".join(parts), tag


# --- steps 3 and 4: the facts above the ion ---------------------------------------


def reagent_brings_o(facts: PairFacts) -> bool:
    """Whether a labelled channel's reagent brings O to the ion: an O line of
    such an ion is no fact of the neutral under ``label_alone_4b``."""
    ion, own = _counts(facts.ion) or {}, _counts(facts.neutral) or {}
    return bool(facts.label_channel) and ion.get("O", 0) > own.get("O", 0)


def positive_facts(
    facts: PairFacts, split: Split, options: Options = FINAL_RUN
) -> tuple[list[tuple[str, str]], bool]:
    """The positive facts of a pinned pair (§8), each ``(kind, text)``, and
    whether the label is its only fact under ``label_alone_4b`` (then no
    fact: such a row reads 4b).

    The own lines are the neutral's elements only, a line of an element the
    channel alone brings never counts; C reads ``13C`` where its reading
    admits the formula's carbon count alone and the open kind otherwise.
    Rule C's batch reading counts only where the own lines do not already
    confirm C.
    """
    neutral = _counts(facts.neutral) or {}
    found: list[tuple[str, str]] = []
    for element in sorted(facts.lines & set(neutral), key=_element_order):
        kind = scale.FACT_LINE_OF_ELEMENT.get(element, scale.FACT_OTHER_LINE)
        if kind == scale.FACT_C13 and facts.c13_exact is False:
            kind = scale.FACT_C13_OPEN
        text = facts.line_texts.get(element) or f"own in-band isotope line ({element})"
        found.append((kind, text))
    if facts.rule_c and "C" in neutral and "C" not in facts.lines:
        kind = (
            scale.FACT_C13 if facts.rule_c_exact is not False else scale.FACT_C13_OPEN
        )
        found.append((kind, facts.rule_c))
    if split.label_pin:
        found.append((scale.FACT_LABEL, "the 15N label"))
    if facts.route:
        found.append((scale.FACT_ROUTE, facts.route))
    label_alone = False
    if options.label_alone_4b and split.label_pin:
        others = [
            (kind, text)
            for kind, text in found
            if kind != scale.FACT_LABEL
            and not (kind == "18O" and reagent_brings_o(facts))
        ]
        if not others:
            label_alone = True
            found = []
    return found, label_alone


_ELEMENT_ORDER = ("C", "S", "Cl", "Br", "Si", "O", "N", "H")


def _element_order(element: str) -> tuple[int, str]:
    return (
        _ELEMENT_ORDER.index(element) if element in _ELEMENT_ORDER else 99,
        element,
    )


def naming(
    facts: PairFacts, has_fact: bool, options: Options = FINAL_RUN
) -> tuple[bool, str, list[str]]:
    """The universe rule on a pinned pair (§7): whether it reads 3c, its
    ``rule_3c_why`` and its tags."""
    universe = facts.universe
    if universe is None:
        return False, "not evaluated: the run recorded no name universe", []
    if not universe.evaluable:
        return (
            False,
            f"not evaluated: {universe.why}" if universe.why else ("not evaluated"),
            [],
        )
    if universe.n is None or universe.n == 0:
        return False, "no compound known for the formula", []
    if universe.n > 1:
        return False, f"{universe.n} compounds for this formula", []
    if not universe.lift or not universe.name:
        return (
            False,
            universe.why
            or ("single compound with no showable name from a lifting source"),
            [],
        )
    if options.series_name_hold and facts.ch2_series >= NAME_HOLD_MIN_MEMBERS:
        return (
            False,
            f"CH2 series member ({facts.ch2_series} members, the ion included): no "
            f"lift from one named compound, {universe.name} stays a candidate",
            [f"name candidate, not 3c (CH2 series member): {universe.name}"],
        )
    if facts.tof and options.tof_3c_base == scale.LEVEL_4A and not has_fact:
        needs = "3c on TOF needs a positive fact (tof_3c_base=4a)"
        return False, needs, [needs]
    return True, f"single named compound: {universe.name}", []


# --- the decision -----------------------------------------------------------------

#: What a 4b lacks for 4a, on an Orbitrap and on a TOF (§2.4).
LIFT_4A = (
    "4a needs a positive fact: an own in-band isotope line of the neutral's "
    "elements (13C only where predicted at S/N 10 or more and inside the run's "
    "own 13C band, or the fixed 0.5 to 2x band where the run has none), rule C's "
    "batch reading within max(1, 10 %) of the carbon count over 8 or more "
    "spectra, the 15N label, or its two routes co-varying above the run's bar"
)
LIFT_4A_TOF = (
    "4a needs a positive fact: an own in-band 37Cl or 81Br line of the neutral, "
    "or its two routes co-varying above the run's bar"
)
LIFT_LABEL_ALONE = (
    "; the 15N label pins the split but is no 4a fact by itself (label_alone_4b on)"
)
LIFT_3 = "level 2 (MS/MS, standards) is not automatic"
LIFT_1 = (
    "level 1 needs an authentic standard on the same instrument and reagent "
    "ion, and an orthogonal method: not automatic"
)
LIFT_ION_ONLY = "ion-only channel: the neutral and the process stay open"
LIFT_REAGENT = "a reagent ion or reagent cluster: not levelled"
LIFT_ASSESSED = (
    "an assessed source: an Orbitrap-class file (R(200) of 50,000 or more), or "
    "a TOF batch with a fitted mass axis"
)
LIFT_UNTESTABLE = "nothing could be enumerated or tested"

#: The words each untestable cause reads (§2.7).
UNTESTABLE_TEXT = {
    "nothing_enumerable": "no ion composition",
    "no_counts": "the committed ion has no element counts",
    "outside_enumerable_space": (
        "the committed neutral lies outside the enumerable space, and no "
        "widening admits it"
    ),
}

#: The 4c ion-only kinds' details.
ION_ONLY_DETAIL = {
    scale.ION_ONLY_ACID_CLUSTER: (
        "the cluster of Y and the organonitrate Y + HNO3 are the same ion"
    ),
    scale.ION_ONLY_CHANNEL: (
        "the channel reads the ion only; the neutral and the process stay open"
    ),
    scale.ION_ONLY_RECORD: "a record is no measurement of its own ion",
    scale.ION_ONLY_REREAD: "the re-read pair is the same ion",
}


def _first(items: Sequence[str], k: int = 6) -> str:
    shown = "; ".join(items[:k])
    more = len(items) - k
    return shown + (f" (+{more} more)" if more > 0 else "")


def _ion_text(facts: PairFacts, left: Sequence[str], shadow: Sequence[str]) -> str:
    counted = [c for c in facts.competitors if c.counted]
    if not counted:
        text = "unique in the calibrated window"
    else:
        by_lines = sum(1 for c in counted if c.excluded_by in ("a", "b", "c", "k"))
        by_series = len(counted) - by_lines - len(left)
        text = (
            f"{len(counted)} competitor{'s' if len(counted) != 1 else ''}; "
            f"isotopes exclude {by_lines}; series excludes {by_series}; "
            + (f"{len(left)} left" if left else "none left")
        )
    if shadow:
        text += f"; {len(shadow)} not counted (element family not open on evidence)"
    return text


def decide(
    facts: PairFacts,
    options: Options = FINAL_RUN,
    *,
    series_out: frozenset[str] = frozenset(),
    split: Optional[Split] = None,
) -> Level:
    """The level of one pooled pair, in the contract's order (module
    docstring): the buckets and no level, then step 0 (:func:`_step_zero`),
    the ion and the split (:func:`_ion_and_split`), and the rungs above them
    (:func:`_rungs`).

    :param facts: The pair's facts.
    :param options: The level options.
    :param series_out: The competitors the series exclusion puts out, by name
        (a batch's fixed point, :func:`decide_source`).
    :param split: The split, where the cluster-partner rule settled it
        (:func:`settle`); else :func:`pin` reads it.
    """
    if facts.not_assessed:
        return Level(
            scale.NOT_ASSESSED,
            f"NA: not assessed on this instrument class ({facts.not_assessed})",
            LIFT_ASSESSED,
            scale.CLAIM_NOT_ASSESSED,
        )
    if facts.no_window:
        return Level(
            None,
            f"no level: {facts.no_window}",
            facts.no_window,
            scale.CLAIM_TENTATIVE,
        )
    identity = reagent_identity(facts.neutral, facts.adduct, facts.polarity)
    if identity:
        return Level(
            scale.REAGENT,
            f"reagent bucket: reagent identity ({identity})",
            LIFT_REAGENT,
            scale.CLAIM_REAGENT,
        )
    left, shadow = competitors_left(facts, series_out)
    ion_text = _ion_text(facts, left, shadow)
    rejected = _step_zero(facts, left, shadow, ion_text)
    if rejected is not None:
        return rejected
    split = split if split is not None else pin(facts)
    held = _ion_and_split(facts, left, shadow, ion_text, split)
    if held is not None:
        return held
    return _rungs(facts, shadow, ion_text, split, options)


def _step_zero(
    facts: PairFacts, left: Sequence[str], shadow: Sequence[str], ion_text: str
) -> Optional[Level]:
    """Step 0's 5b (§4): a veto, the reading's own lines, a setter of
    implausible chemistry, or nothing to enumerate; None where none holds."""
    tokens, notes, words = _rejections(facts)
    under = tuple(f"ceiling under 5b: {token}" for token in _ceilings(facts))
    if tokens:
        return Level(
            scale.LEVEL_5B,
            f"5b: rejected: {'; '.join(words)}; ion: {ion_text}",
            f"refuted: {'; '.join(words)}",
            scale.CLAIM_TENTATIVE,
            competitors_left=tuple(left),
            not_counted=tuple(shadow),
            rejected_by=tuple(tokens),
            rejected_note=tuple(notes),
            tags=under,
        )
    if facts.untestable:
        cause = UNTESTABLE_TEXT.get(facts.untestable, facts.untestable)
        return Level(
            scale.LEVEL_5B,
            f"5b: untestable: {cause}",
            LIFT_UNTESTABLE,
            scale.CLAIM_TENTATIVE,
            untested=(facts.untestable,),
            rejected_note=(cause,),
            tags=under,
        )
    return None


def _ion_and_split(
    facts: PairFacts,
    left: Sequence[str],
    shadow: Sequence[str],
    ion_text: str,
    split: Split,
) -> Optional[Level]:
    """Step 1's 5a (a competitor left, §5), a 5a ceiling (§4, §1.3), and
    step 2's 4c (an ion-only reading, or the split open, §6, §8); None where
    the ion is established and its split pinned."""
    ceilings = _ceilings(facts)
    if left:
        return Level(
            scale.LEVEL_5A,
            f"5a: competitors left ({len(left)}); ion: {ion_text}",
            f"competitors left: {_first(list(left))}",
            scale.CLAIM_TENTATIVE,
            competitors_left=tuple(left),
            not_counted=tuple(shadow),
            ceilings=tuple(ceilings),
        )
    if ceilings:
        return Level(
            scale.LEVEL_5A,
            f"5a: {CEILING_TEXT[ceilings[0]]}; ion: {ion_text}; split: "
            f"{'pinned' if split.pinned else 'open'} -- {split.how}",
            CEILING_TEXT[ceilings[0]],
            scale.CLAIM_TENTATIVE,
            not_counted=tuple(shadow),
            ceilings=tuple(ceilings),
            split=split,
        )
    tags = tuple(tag for tag in (split.amine_tag,) if tag)
    if facts.ion_only:
        detail = ION_ONLY_DETAIL.get(facts.ion_only, "")
        return Level(
            scale.LEVEL_4C,
            f"4c (ion formula only): ion: {ion_text}; split: open -- {split.how}",
            LIFT_ION_ONLY,
            scale.CLAIM_ION,
            not_counted=tuple(shadow),
            split=split,
            ion_only_why=scale.ion_only_why_text(
                facts.ion_only, f"{facts.adduct}: {detail}" if detail else ""
            ),
            tags=tags,
        )
    if not split.pinned:
        return Level(
            scale.LEVEL_4C,
            f"4c (ion formula only): ion: {ion_text}; split: open -- {split.how}",
            f"split not pinned: {split.how}",
            scale.CLAIM_ION,
            not_counted=tuple(shadow),
            split=split,
            ion_only_why=scale.ion_only_why_text(scale.ION_ONLY_SPLIT_OPEN, split.how),
            tags=tags,
        )
    return None


def _rungs(
    facts: PairFacts,
    shadow: Sequence[str],
    ion_text: str,
    split: Split,
    options: Options,
) -> Level:
    """The rungs above an established ion with its split pinned: 2c, 3c, 4a
    or 4b (§7, §8). One fact lifts one rung: the enumeration is 2c's, the
    named compound 3c's, and the positive facts 4a's."""
    tags = tuple(tag for tag in (split.amine_tag,) if tag)
    found, label_alone = positive_facts(facts, split, options)
    has_fact = bool(found)
    kinds = frozenset(kind for kind, _ in found)
    fact_text = "; ".join(text for _, text in found) if found else "none"
    if label_alone:
        fact_text = (
            "none (15N label alone: the label pins the split; no other positive fact)"
        )
        tags += ("15N label alone: no 4a fact (the label pins the split)",)
    named, rule_3c_why, naming_tags = naming(facts, has_fact, options)
    tags += tuple(naming_tags)
    head = f"ion: {ion_text}; split: pinned -- {split.how}; positive fact: {fact_text}"
    lift_4a = (LIFT_4A_TOF if facts.tof else LIFT_4A) + (
        LIFT_LABEL_ALONE if label_alone else ""
    )
    lift_3c = (
        "3c needs exactly one compound for the formula, named by a lifting "
        f"source: {rule_3c_why}"
    )
    rungs: tuple[tuple[str, str], ...] = (
        ((scale.LEVEL_4A, ", ".join(sorted(kinds))),) if has_fact else ()
    )
    common = dict(
        not_counted=tuple(shadow),
        split=split,
        positive_fact=fact_text if has_fact else "",
        fact_kinds=kinds,
        rule_3c_why=rule_3c_why,
        tags=tags,
    )
    if has_fact and facts.structures == SINGLE_STRUCTURE:
        return Level(
            scale.LEVEL_2C,
            f"2c (4a + the formula permits one structure, by enumeration): {head}",
            LIFT_1,
            scale.CLAIM_IDENTIFIED,
            rung_base=scale.LEVEL_4A,
            rungs=(*rungs, (scale.LEVEL_2C, "enumeration")),
            **common,
        )
    if named:
        return Level(
            scale.LEVEL_3C,
            "3c (split pinned + one compound for the formula in the universe, "
            f"named by a lifting source): {head}; universe: {rule_3c_why}",
            LIFT_3
            if has_fact
            else f"{lift_4a}; a positive fact puts the 3c on 4a; {LIFT_3}",
            scale.CLAIM_IDENTIFIED,
            rung_base=scale.LEVEL_4A if has_fact else scale.LEVEL_4B,
            rungs=(*rungs, (scale.LEVEL_3C, "single named compound")),
            **common,
        )
    if has_fact:
        return Level(
            scale.LEVEL_4A,
            f"4a (split pinned + positive fact): {head}",
            lift_3c,
            scale.CLAIM_NEUTRAL,
            rung_base=scale.LEVEL_4A,
            rungs=rungs,
            **common,
        )
    return Level(
        scale.LEVEL_4B,
        f"4b (split pinned, no positive fact): {head}",
        f"{lift_4a}; {lift_3c}",
        scale.CLAIM_NEUTRAL,
        **common,
    )


# --- a source: the series exclusion's fixed point ---------------------------------

#: How many passes the series exclusion iterates to its fixed point (§5.4).
MAX_PASSES = 20


def anchors_of(
    facts: Sequence[PairFacts],
    levels: Sequence[Level],
    two_routes: Sequence[bool],
) -> frozenset[int]:
    """The pairs the internal pass reads through two routes (§5.4): seen
    through two of the reagent's own routes with their committed neutral
    plausible, and not rejected, untestable, left with a competitor, under a
    ceiling or ion-only. The pass reads the routes before it asks whether the
    split is pinned, so an open split anchors as well (peaky's in-pass order:
    routes come before the pin)."""
    found = set()
    for index, (pair, level, routes) in enumerate(zip(facts, levels, two_routes)):
        if not routes or pair.ion_only:
            continue
        if level.level in (
            None,
            scale.REAGENT,
            scale.NOT_ASSESSED,
            scale.LEVEL_5A,
            scale.LEVEL_5B,
        ):
            continue
        found.add(index)
    return frozenset(found)


def decide_source(
    facts: Sequence[PairFacts],
    *,
    options: Options = FINAL_RUN,
    two_routes: Optional[Sequence[bool]] = None,
    series: Optional[Callable[[frozenset[int]], Mapping[int, frozenset[str]]]] = None,
) -> tuple[list[Level], dict]:
    """The levels of a source's pairs, the series exclusion iterated with its
    anchors to a fixed point (§5.4).

    :param facts: Every pair of the source.
    :param two_routes: Per pair, whether two of the reagent's own routes see
        it (the anchors' route tag); None reads none.
    :param series: Given the anchors (pair indexes), the competitors the
        series exclusion puts out, per pair index by name; None runs no
        series exclusion (a sample alone).
    :return: The levels, in the order of ``facts``, and the pass's record:
        ``passes`` and the anchors.
    """
    routes = list(two_routes) if two_routes is not None else [False] * len(facts)
    out: dict[int, frozenset[str]] = {}
    levels = [decide(pair, options) for pair in facts]
    passes = 1
    anchors: frozenset[int] = frozenset()
    if series is not None:
        for passes in range(1, MAX_PASSES + 1):
            anchors = anchors_of(facts, levels, routes)
            new_out = {
                index: names for index, names in series(anchors).items() if names
            }
            new_levels = [
                decide(pair, options, series_out=new_out.get(index, frozenset()))
                for index, pair in enumerate(facts)
            ]
            converged = new_out == out and [one.level for one in new_levels] == [
                one.level for one in levels
            ]
            out, levels = new_out, new_levels
            if converged:
                break
    return levels, {
        "passes": passes,
        "anchors": sorted(anchors),
        "series_out": {str(index): sorted(names) for index, names in out.items()},
    }


# --- the urea cluster-partner rule ------------------------------------------------

#: The urea cluster's channel, and its covalent X + urea reading's.
UREA_CLUSTER = "[M+CH4N2O+H]+"


@dataclass(frozen=True)
class PartnerFacts:
    """What the urea cluster-partner rule reads of a cluster (§7.0, 11.24):

    :ivar partner_level: Its ``[M+H]+`` partner's level without this pair
        (a), or None where the run has no such partner pair.
    :ivar r: The pair's r beyond the common trend (b), or None.
    :ivar spectra: The spectra that r is over.
    :ivar y_committed: Y = X + urea is committed as ``[M+H]+`` (e).
    :ivar y_covarying: Y is committed on another adduct, co-varying with the
        cluster at (b)'s r, bar and spectra (e).
    """

    partner_level: Optional[str] = None
    r: Optional[float] = None
    spectra: int = 0
    y_committed: bool = False
    y_covarying: bool = False


_PARTNER_LEVELS = frozenset({"2c", "3b", "3c", "4a", "4b"})


def settle(
    facts: PairFacts, partner: PartnerFacts, options: Options = FINAL_RUN
) -> Optional[Split]:
    """The urea cluster-partner rule (``cluster_partner``, on in the final
    run): a urea cluster whose split is open only against its covalent X +
    urea reading Y is pinned as the cluster where (a) its ``[M+H]+`` partner
    reads 4b or better without this pair, (b) the two co-vary beyond the
    common trend at r 0.9 or more over 30 spectra or more, (c) the cluster
    passes its own tests, (d) no third decomposition is left, and (e) Y has
    no evidence of its own. None where it does not settle.

    Out of scope: a TOF (no route record reads a positive TOF), a composite
    profile and ``[M+NH4]+``."""
    if not options.cluster_partner or facts.tof or not facts.uronium:
        return None
    if not same_channel(facts.adduct, UREA_CLUSTER):
        return None
    split = pin(facts)
    if split.pinned or facts.ion_only:
        return None
    others = [r for r in split.live if not r.committed]
    if len(others) != 1 or not _is_mh(others[0].adduct):
        return None
    y = others[0]
    if partner.partner_level not in _PARTNER_LEVELS:
        return None
    if partner.r is None or partner.r < options.cluster_partner_min_r:
        return None
    if partner.spectra < options.cluster_partner_min_points:
        return None
    if facts.vetoes or facts.contradicted:
        return None
    if partner.y_committed or partner.y_covarying:
        return None
    return Split(
        True,
        f"cluster partner: its [M+H]+ partner reads {partner.partner_level} and "
        f"co-varies beyond the common trend at r {partner.r:.2f} over "
        f"{partner.spectra} spectra; the covalent reading {y.text} has no "
        f"evidence of its own",
        live=tuple(r for r in split.live if r.committed),
    )


def with_partner(
    facts: PairFacts,
    level: Level,
    partner: Optional[PartnerFacts],
    options: Options = FINAL_RUN,
    *,
    series_out: frozenset[str] = frozenset(),
) -> Level:
    """A level with the cluster-partner rule applied over it, an overlay on
    the converged pass: only where the open split is the row's one hold (it
    reads 4c, split open). The settling pair's route fact counts once: on
    the settled row it is no fact."""
    if partner is None or level.level != scale.LEVEL_4C or facts.ion_only:
        return level
    settled = settle(facts, partner, options)
    if settled is None:
        return level
    return decide(
        replace(facts, route=""), options, series_out=series_out, split=settled
    )


__all__ = [
    "FINAL_RUN",
    "RULES_VERSION",
    "AmineCall",
    "Competitor",
    "Level",
    "Options",
    "PairFacts",
    "PartnerFacts",
    "Reading",
    "Split",
    "Universe",
    "Veto",
    "competitors_left",
    "decide",
    "decide_source",
    "naming",
    "pin",
    "positive_facts",
    "reagent_identity",
    "settle",
    "setters_of",
    "with_partner",
]
