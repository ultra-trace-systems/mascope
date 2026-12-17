"""What a reader may state of a committed row: its identification level.

The tier says how confident the run is in a formula reading. It cannot say
what a reader may state of the row, or which test is missing for more. The
identification level does, in the scale peaky and Mascope share (decision 38
of the assignment quality plan; ``docs/dev/assignment_confidence.md``, "P4
design: the identification level"): Schymanski's five numbers with their 2014
meaning, and a letter for the kind of evidence that earned each.

== =========================================================================
5b  A measured mass, the reading refuted by its isotopes, chemically
    implausible, or untestable.
5a  A measured mass; a rival on the shortlist that no test excluded, listed.
4b  The ion's formula: every rival excluded, the molecule-reagent split open.
4a  The neutral formula: every rival excluded, the split pinned.
3a  Data and list agree.          (later steps: 5.8b2, 5.8d)
3b  One functional group.         (5.8b by ionization; 5.8e by MS/MS)
3c  A context list.               (5.8b2)
3d  A homologue series.           (5.8d)
2a  A library spectrum.           (5.8e, offered to a person)
2b  Diagnostic evidence.          (5.8b by a one-structure mark; 5.8e)
1   Confirmed, by a person only.  (5.8f)
== =========================================================================

This module states the formula levels a sample's run can state (step 5.8):
5b, 5a, 4b and 4a; and, on a row at 4a, the structure its run's chemistry
data says (step 5.8b): 3b by ionization and 2b on a one-structure mark. The
letters name the kind of evidence, not a rank inside a number. Every one is
read from facts the run already records: a row's own (``peak_facts``), which
the tiering pass and the rival tests (``rival_tests``) record and this module
reads (:func:`peak_facts.fact_of`, which reads a row from before them off its
tier reasons), and the records of the passes before. Nothing here measures
anything new about the winner, and the level moves no tier, role, member or
claim. The level and the tier read the facts and never each other
(``docs/dev/assignment_levels.md``, "The three parts"; ``tooling/structure.py``
fails a module of one that imports one of the other).

Each committed monoisotopic row is read in order:

- **5b, refuted or untestable.** Refuted by its isotopes: a line of its
  predicted envelope the detectability gate says the spectrum should show is
  absent (``peak_facts.ABSENT_LINE``, step 3.4e). Implausible: its
  plausibility is under the floor of the P1 layer, the formula-shape table's
  (``formula_shape.PLAUSIBILITY_FLOOR``), a graph no molecule has.
  Untestable: the instrument did not separate its peak from a neighbour
  (``peak_facts.UNRESOLVED_PEAK``, step 3.4f), so neither its mass nor its
  height was measured. A stamped line under a halogen-free reading is the
  batch's fact, read by step 5.8c (``batch_level``).
- **5a, rivals remain.** The row's measured shortlist holds a rival no test
  excluded; the row lists each. The shortlist is the row's rival set
  (``rival_set.RIVAL_SET``), the one the density and the arbitration read:
  every other ion the run measured on the peak, at the model its caps read.
  A Stage A row's is complete where the formula search measured its peak
  (``list_election.GRID_RIVALS``); one the search did not measure was
  competed against the lists' formulas alone. There the set holds every
  formula the search scored beside the reading whose line the gate kept on
  the peak, those the fit alone could not separate with the rest, and the
  ions the search's candidate limit left unscored are counted as rivals not
  tested. An untargeted winner's is complete only where step 4.15 measured
  its formula-only shortlist (``list_election.MEASURED_SHORTLIST``), which is
  off by default; a row without one reads 5a with "rivals not measured" and
  the lift :data:`LIFT_RIVALS_UNMEASURED`, since the level does not assume an
  exclusion it did not see. A rival the set measured past the ten it names
  is read by its fit alone, which the set records as a count: one whose fit
  ties the reading's (``rival_set.RIVALS_UNLISTED_TIED``) stays open, and
  the others are out by mass (``rival_set.unlisted_out``). Nor does the
  level assume, on an untargeted winner, an exclusion of a formula the cap
  on stored alternatives left out that the set does not hold:
  a formula-only entry of the shortlist, which no pass measured
  (``cut_contenders.FORMULA_ONLY_PAST_CAP``), or a losing contender no frame measured
  on the peak (``rival_set.CONTENDERS_NOT_HELD``). A contender the cap cut and
  the set holds is one of its rivals, named or counted past its ten.
  A row with asked lines it could not read is 5a (``peak_facts.UNREAD_LINE``,
  ``line_reading.unread_five_a``).
- **4, every rival excluded.** Each rival is out on a named test, which the
  rival tests ran and recorded (``rival_tests``, ``peak_facts.RIVALS``):

  - ``mass``: its fit at the run's width, mass and isotope pattern together,
    is under the winner's by more than the arbitration's tie margin
    (``arbitration.tie_gap``), or no channel of the run places it on the peak
    at all. The test reads the fits, where the density reads the evidence
    (fit x plausibility): a test excludes a rival on what the spectrum
    measured, and plausibility excludes nothing (below);
  - ``isotopes``: a line of the winner's own pattern is committed with it and
    tracks it (``peak_facts.follows_its_owner``) and names a heavy isotope of an
    element the rival's ion lacks, or a line the rival's own envelope predicts
    is absent where the detectability gate says it would show (the absent-line
    rule asked of the rival);
  - ``second_channel``: another channel of the run commits the winner's
    neutral on a separated peak and no channel commits the rival's (step 2.3).
    Not on a TOF, where a second reagent lifts a row only where the channels
    co-vary (step 5.8d).

  A rival held back only by a prior (step 3.6) or by plausibility is not out:
  it stays listed, *open*, with what held it. ``no_close_rival`` is not read
  as an exclusion: it says the peak's evidence separated the winner, not that
  each rival failed a test, so the mapping reads the shortlist.
- **4b or 4a.** 4b where the cross-channel pass found the ion reads as another
  molecule too and nothing settled which (``ambiguous_nitrogen``,
  ``ambiguous_adduct``, a reference mirror row's other readings included). 4a
  where the split is pinned: something settled it (``same_ion_settled``), the
  run's reagent is labelled, a second channel commits the neutral (read as
  the rival test reads one: on a separated peak, and not on a TOF), or no
  other split of the ion was found under the run's channels.
- **2b or 3b, on a row at 4a only.** 2b where a cited list marks the row's
  formula as having one plausible structure (a list identity of the row
  carrying the mark, ``mascope_reference.peaklist.ONE_STRUCTURE``, with the
  work that says so): the row names the structure, the list and the work.
  3b where the row's channel says one functional group through the class
  table of the run's reagent profile
  (``mascope_tools.composition.profiles.IonizationClass``): a nitrate
  reagent's ``[M-H]-`` an acidic hydrogen, so "an acid of this formula". The
  row names the class and its citation, never a compound. A row that earns
  both shows 2b, the class named in its evidence line. Both tables are
  chemistry as data, authored and cited by peaky's owner (PKY-39); a row
  under 4a reads neither, since a structure is said only of a pinned neutral
  formula. 3c and 3a, a context list, come with step 5.8b2: a list the
  run's environment selected through its regimes, once the run records that
  selection (MAS-342; the plan owner's call of 2026-11-24, MAS-1259).

An isotopologue row shows its owner's level. Reagent and artifact rows commit
no formula and carry none.

Each row records its level under :data:`IDENTIFICATION_LEVEL`: ``level``,
``evidence`` (one line naming what earned it), ``lift`` (written from the
tests it is missing), the ``facts`` read, each named with the record it was
read from, the ``rivals``, each with the ``test`` that excluded it or
``open``, and ``rivals_unlisted``, the open rivals it does not list, of which
``rivals_unscored`` are the ions the formula search did not score and
``rivals_unlisted_tied`` the ones the rival set measured and whose fit ties
the reading's. The run records the rules' version
(``level_rules_version``) and the count per level beside its tiering record,
under a key of its own (:data:`LEVEL_SUMMARY`).

The rules are versioned (:data:`LEVEL_RULES_VERSION`) and bumped when a fact
they read, a rule in them, or the order that picks one letter of a number
changes, as the tier rule set is. It is not ``level_mapping_version``, the
published name of the claims' evidence-to-level mapping.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from mascope_backend.api.new.peak_assignments.claims import REVIEW_LEVEL
from mascope_backend.api.new.peak_assignments.cross_channel import (
    AMBIGUITY_REASONS,
    SAME_ION_SETTLED,
    SETTLED_BY_PARTNER,
    SETTLED_BY_RADICAL,
    SETTLED_BY_SECOND_CHANNEL,
    ambiguity_detail,
    carries_label,
    channels_by_neutral,
    settled_detail,
)
from mascope_backend.api.new.peak_assignments.engine import MEASURED_SHORTLIST
from mascope_backend.api.new.peak_assignments.line_reading import (
    LineGate,
    unread_five_a,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    ABSENT_LINE,
    PREDICTED_ENVELOPE,
    UNREAD_LINE,
    UNRESOLVED_PEAK,
    _count_word,
    fact_of,
    isotope_lines,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.rival_set import (
    RIVAL_SET,
    RIVALS_UNLISTED_TIED,
    unlisted_out,
    unlisted_ties,
)
from mascope_backend.api.new.peak_assignments.rival_tests import (
    OPEN,
    TEST_ISOTOPES,
    TEST_MASS,
    TEST_SECOND_CHANNEL,
    Rival,
    RivalContext,
    _corroborating_channels,
    _fit,
    _ion_counts,
    judge_rivals,
    shortlist,
    unscored_rivals,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    LEVELS_KEY,
    ROLE_ISO_CHILD,
    ROLE_M0,
)
from mascope_reference.peaklist import ONE_STRUCTURE
from mascope_tools.composition import formula_shape
from mascope_tools.composition.heuristic_filter import (
    ISOTOPE_CANDIDATE_LIMIT,
    element_counts,
    formula_plausibility,
)
from mascope_tools.composition.mechanism_notation import parse_mechanism
from mascope_tools.composition.profiles import (
    ChemistryContext,
    IonizationClass,
    ReagentProfile,
    ionization_class,
)


#: Bumped whenever a fact the rules read, a rule, or the order that picks one
#: letter of a number changes. Recorded on the run beside the tier rule set
#: (``tiering.TIERING_RULES_VERSION``), as ``level_rules_version``, because a
#: level is only comparable across runs together with the rules that stated
#: it. 2 (MAS-1072): the shortlist is the row's rival set, the rivals its
#: density counts, at the model its caps read. 3 (MAS-939): a row at 4a reads
#: 2b on a cited list's one-structure mark and 3b on its channel's class, and
#: its lift names a context list for the run's chemistry. 4 (MAS-975): a list
#: row's shortlist holds the grid formulas its fit alone could not separate,
#: which only plausibility held back, and its unlisted rivals count the ions
#: the formula search left unscored past its candidate limit. 5 (MAS-1185):
#: an untargeted winner's unlisted rivals count, of the formulas the cap on
#: its stored alternatives cut, the formula-only entries and the contenders
#: its rival set does not hold, not every formula cut. 6 (MAS-940): a row at
#: 5a with a measured shortlist records the split it would read at 4
#: (:data:`SPLIT`), and a rival that reads the peak as another ion's isotope
#: line says so, for the batch's level to read (``batch_level``); a batch peak
#: states a level of its own from its members' and the batch's isotope checks.
#: 7 (MAS-1396): the shortlist is every formula the search scored beside the
#: reading whose line the gate kept on the peak, not the ones its ranking could
#: not separate; and of the rivals the set measured past its named ones, those
#: whose fit ties the reading's are open and the rest are out by mass, where
#: each read as not tested.
#: 8 (MAS-1288): a row with lines it could not read reads 5a, naming them.
LEVEL_RULES_VERSION = 8

#: The provenance key a committed row's level is recorded under.
IDENTIFICATION_LEVEL = "identification_level"

#: The key a row at 5a with a measured shortlist records its molecule-reagent
#: split under (``level``, ``evidence``, ``lift``, ``fact``): the letter of 4
#: it reads once no rival is left open, which a batch's isotope check that
#: puts its open rivals out lifts it to (step 5.8c, ``batch_level``).
SPLIT = "split"

#: The key the run's record keeps the level pass's summary under, beside its
#: tiering record (``row_terms.LEVELS_KEY``). A run from before MAS-1650 keeps
#: it inside the tiering record, under the same key; a reader takes that where
#: this one is missing.
LEVEL_SUMMARY = LEVELS_KEY

#: The row's column the level alone is stored in (``PeakAssignment.level``),
#: beside its tier, for the ledgers to filter and count on.
LEVEL_COLUMN = "level"

#: The scale's vocabulary, every level a row, an import or a claim may state:
#: the number first, then its letter. The letters name a kind of evidence, not
#: a rank inside the number, so this order sorts and nothing more.
LEVELS = ("1", "2a", "2b", "3a", "3b", "3c", "3d", "4a", "4b", "5a", "5b")

#: The levels an engine may state: every level but 1, a confirmed structure,
#: which a person alone states in review (``claims.REVIEW_LEVEL``, step 5.8f).
#: Every record this module writes is checked against it
#: (:func:`engine_stated`). An import's ``engine_level`` is on the reference's
#: scale instead (``schemas_vocabulary.SharedScaleLevel``).
ENGINE_LEVELS = tuple(level for level in LEVELS if level != REVIEW_LEVEL)

#: The levels this module states; the rest come with the steps that read the
#: evidence they name (5.8b to 5.8f).
LEVEL_2B = "2b"
LEVEL_3B = "3b"
LEVEL_4A = "4a"
LEVEL_4B = "4b"
LEVEL_5A = "5a"
LEVEL_5B = "5b"

#: The provenance record a row's list identities are in: every compound a
#: reference source names for its formula, each with the cross-references its
#: list carries (``listing.reference_listing``).
REFERENCE_IDENTITIES = "reference_identities"

#: What would lift a row at 5a whose rivals no pass measured: an untargeted
#: winner's shortlist where step 4.15 did not run, or a formula-only entry of
#: one; the rivals past its stored shortlist; the search's candidates past its
#: fixed limit. None names an action: no setting of the app measures them (it
#: offers no ``stage_b_confidence``), so "measure the shortlist" and its kin
#: named steps no reader could take (MAS-1336, MAS-1364). Wording only: the
#: rules' version is not bumped, since no level, fact or rule moves.
LIFT_RIVALS_UNMEASURED = "its rivals measured: this run did not measure them"
LIFT_PAST_CAP_UNMEASURED = (
    "the rivals past the stored shortlist measured: this run did not measure them"
)
LIFT_UNSCORED = (
    "the formula search's candidates past its limit scored: no setting raises the limit"
)
#: :data:`LIFT_RIVALS_UNMEASURED` as runs before MAS-1336 stored it.
LIFT_RIVALS_UNMEASURED_BEFORE = "measure the shortlist"

#: What would exclude the rivals its set measured, does not name, and ties by fit.
LIFT_UNLISTED_TIED = (
    "exclude the tied rivals not listed: an isotope line they cannot make, or a "
    "second channel they do not share"
)

#: What would lift a row at 4a, and at 3b (a class, no compound). Runs read no
#: context list yet (step 5.8b2): the clause saying so goes once they do.
LIFT_4A = "MS/MS; a context list for the run's chemistry, which runs do not read yet"
LIFT_3B = (
    "MS/MS; a context list for the run's chemistry naming a compound of this "
    "formula, which runs do not read yet"
)

#: What would lift a row at 2b: only a person states level 1 (step 5.8f).
LIFT_2B = (
    "level 1, in review: a person's claim on an authentic standard measured "
    "on this instrument with the same reagent chemistry"
)


def is_level(value: Any) -> bool:
    """Whether a value is a level of the scale (:data:`LEVELS`)."""
    return isinstance(value, str) and value in LEVELS


def engine_stated(record: dict) -> dict:
    """A level record as the engine may write it: never level 1.

    :param record: A record :data:`IDENTIFICATION_LEVEL` holds.
    :return: The record.
    :raises ValueError: On a record at level 1, which only a person's claim
        states (``claims``); an engine path that reached it would put a
        confirmed structure on a row nobody confirmed.
    """
    if record.get("level") == REVIEW_LEVEL:
        raise ValueError(
            "Level 1 is a person's claim in review; no engine path states it"
        )
    return record


def _plural(count: int, word: str) -> str:
    return f"{_count_word(count)} {word}{'' if count == 1 else 's'}"


@dataclass
class LevelContext(RivalContext):
    """What the level pass reads of the run beside the row: what the rival
    tests read (``rival_tests.RivalContext``), and the run's reagent profile,
    whose class table a row at 4a is read through for 3b; None reads none."""

    profile: ReagentProfile | None = None


def _fact(fact: str, record: str, detail: str | None = None) -> dict:
    return {"fact": fact, "record": record, **({"detail": detail} if detail else {})}


def _refuted(row: dict) -> tuple[list[str], list[str], list[dict]]:
    """What puts a row at 5b: its evidence lines, its lifts and its facts."""
    evidence: list[str] = []
    lift: list[str] = []
    facts: list[dict] = []
    absent, read_from = fact_of(row, ABSENT_LINE)
    if absent is not None:
        evidence.append(f"refuted by its isotopes: {absent.get('detail')}")
        lift.append("another reading of the peak, whose lines the spectrum holds")
        facts.append(_fact(ABSENT_LINE, read_from, absent.get("detail")))
    formula = str(row.get("assigned_formula") or "")
    plausibility = _fit(_provenance(row).get("plausibility"))
    if plausibility is None:
        plausibility = float(formula_plausibility(formula))
    floor = formula_shape.PLAUSIBILITY_FLOOR
    if plausibility < floor:
        evidence.append(
            f"implausible: {formula} has a plausibility of {plausibility:.2f}, "
            f"under the floor of {floor:g} a possible molecule holds"
        )
        lift.append("another reading of the peak: no molecule has this formula")
        facts.append(_fact("plausibility", "plausibility", f"{plausibility:.4f}"))
    unresolved, read_from = fact_of(row, UNRESOLVED_PEAK)
    if unresolved is not None:
        evidence.append(f"untestable: {unresolved.get('detail')}")
        lift.append(
            "a separated peak: more resolving power, or the neutral through "
            "another channel on a peak the instrument separates"
        )
        facts.append(_fact(UNRESOLVED_PEAK, read_from, unresolved.get("detail")))
    return evidence, lift, facts


def _split(row: dict, ctx: LevelContext) -> tuple[str, str, str, dict]:
    """Whether the molecule-reagent split is pinned: 4a or 4b, with the
    evidence line, the lift and the fact it was read from."""
    cross_channel = _provenance(row).get("cross_channel")
    if not isinstance(cross_channel, dict):
        return (
            LEVEL_4B,
            "the split of the ion into molecule and reagent was not read",
            "read the split: a second channel committing the neutral, a labelled "
            "reagent, or MS/MS",
            _fact("split", "cross_channel", "not recorded"),
        )
    for rule in AMBIGUITY_REASONS:
        ambiguity = cross_channel.get(rule)
        if isinstance(ambiguity, dict):
            return (
                LEVEL_4B,
                f"the split is open: {ambiguity_detail(row, rule, ambiguity)}",
                f"settle the split: a second channel committing "
                f"{row.get('assigned_formula')} that the other reading cannot "
                "share, a labelled reagent, or MS/MS",
                _fact(rule, f"cross_channel.{rule}"),
            )
    lift = LIFT_4A
    settled = cross_channel.get(SAME_ION_SETTLED)
    if isinstance(settled, dict):
        by = {
            SETTLED_BY_SECOND_CHANNEL: "a second channel",
            SETTLED_BY_PARTNER: "the stronger partner",
            SETTLED_BY_RADICAL: "the other reading being a radical",
        }.get(settled.get("by"), "the cross-channel pass")
        return (
            LEVEL_4A,
            f"the split is pinned by {by}: {settled_detail(row, settled)}",
            lift,
            _fact(
                SAME_ION_SETTLED, f"cross_channel.{SAME_ION_SETTLED}", settled.get("by")
            ),
        )
    notation = ctx.notation_by_id.get(str(row.get("ionization_mechanism_id")))
    if carries_label(notation) or carries_label(row.get("ion_formula")):
        return (
            LEVEL_4A,
            f"the split is pinned by the labelled reagent of {notation or 'its channel'}, "
            "whose label tells the reagent's atoms from the molecule's",
            lift,
            _fact("labelled_reagent", "ionization_mechanism", notation),
        )
    # A second channel is read here as the rival test reads it
    # (:func:`judge_rival`): not on a TOF, where a second reagent pins a row
    # only where the channels co-vary (step 5.8d), and only through a
    # channel on a peak the instrument separated, where the run recorded it.
    through = [] if ctx.tof else _corroborating_channels(row, ctx)
    if through:
        return (
            LEVEL_4A,
            f"the split is pinned by a second channel: the same neutral is "
            f"also committed through {', '.join(through)}",
            lift,
            _fact("second_channel", "cross_channel", ", ".join(through)),
        )
    held = held_units(row, notation, ctx.notation_by_id.values())
    settle = (
        f"settle the split: a second channel committing "
        f"{row.get('assigned_formula')}, a labelled reagent, or MS/MS"
    )
    if held is None:
        return (
            LEVEL_4B,
            "the split is open: the ion's formula could not be read for the "
            "reagent units it holds",
            settle,
            _fact("reagent_units", "ion_formula", "unread"),
        )
    if held:
        named = ", ".join(f"the {unit} of {channel}" for channel, unit in held)
        return (
            LEVEL_4B,
            f"the split is open: the ion could hold {named}, so it may be another "
            "molecule through another channel, and nothing settled which",
            settle,
            _fact("reagent_units", "ionization_mechanism", named),
        )
    return (
        LEVEL_4A,
        "the split is pinned: one plausible decomposition, the ion holding no "
        "reagent unit of the run's channels",
        lift,
        _fact("one_decomposition", "ionization_mechanism"),
    )


def reagent_unit(notation: str | None) -> str | None:
    """The unit a channel adds to the molecule, or None for one that adds none.

    A cluster or adduct channel adds a reagent unit (``NO3`` under
    ``[M+NO3]-``, ``Br`` under ``[M+Br]-``, the urea of ``[M+CH4N2O+H]+``);
    a proton, a removal and an electron transfer add none.
    """
    if not notation:
        return None
    try:
        parts = parse_mechanism(notation)
    except Exception:  # noqa: BLE001 - a notation nothing reads adds no unit here
        return None
    if not parts.addition or not parts.moiety:
        return None
    unit = re.sub(r"^\((.+)\)H$", r"\1", parts.moiety)
    if re.fullmatch(r"[()H\d]*", unit):
        return None
    return unit.replace("(", "").replace(")", "")


def held_units(
    row: dict, own: str | None, notations: Iterable[str]
) -> list[tuple[str, str]] | None:
    """The run's reagent units the row's ion could be read as holding.

    The 4a decomposition rule (the confidence note's point 4): the ion reads
    only as the molecule's own where its formula cannot hold the unit any
    other channel of the run adds - no N under nitrate, since the cluster's
    NO3 brings one; no Br under bromide; fewer than two N under uronium,
    since urea brings two. An ion read through a channel that adds a unit
    holds that unit, and reads another way wherever the run has another
    channel to read it through.

    :param row: The committed monoisotopic row.
    :param own: The row's own channel, by its notation.
    :param notations: The run's channels.
    :return: ``(channel, unit)`` per unit the ion could hold, or None where
        the ion's formula cannot be read.
    """
    ion = _ion_counts(row.get("ion_formula"))
    if ion is None:
        return None
    channels = sorted({str(n) for n in notations if n})
    others = [channel for channel in channels if channel != own]
    held: list[tuple[str, str]] = []
    own_unit = reagent_unit(own)
    if own_unit is not None and others:
        held.append((str(own), own_unit))
    for channel in others:
        unit = reagent_unit(channel)
        counts = element_counts(unit) if unit else None
        if counts and all(ion.get(element, 0) >= n for element, n in counts.items()):
            held.append((channel, unit))
    return held


def one_structure_marks(row: dict) -> list[dict]:
    """The compounds a cited list marks as the row's formula's one plausible
    structure (level 2b).

    Read off the row's list identities (:data:`REFERENCE_IDENTITIES`): an
    identity whose list marks it (``xrefs.one_structure``) with a work found
    by its DOI or ISBN. A mark that cites no such work is not read, whatever
    loaded it, and a structure database's identity carries none: its records
    are not a list's chemistry data.

    :param row: A committed monoisotopic row.
    :return: Per mark, in the row's order: the ``name`` it marks, the
        ``source`` list, and the ``reference`` that says so.
    """
    marks = []
    for identity in _provenance(row).get(REFERENCE_IDENTITIES) or []:
        if not isinstance(identity, dict):
            continue
        xrefs = identity.get("xrefs")
        mark = xrefs.get(ONE_STRUCTURE) if isinstance(xrefs, dict) else None
        if not isinstance(mark, dict):
            continue
        reference = {
            key: mark[key]
            for key in ("citation", "doi", "isbn")
            if isinstance(mark.get(key), str) and mark[key].strip()
        }
        if not reference.keys() & {"doi", "isbn"}:
            continue
        marks.append(
            {
                "name": identity.get("name") or row.get("assigned_formula"),
                "source": identity.get("source"),
                "reference": reference,
            }
        )
    return marks


def _cited(references: Iterable[dict]) -> str:
    """Works for a person, each once: the citation and what finds it."""
    texts: list[str] = []
    for reference in references:
        found_by = reference.get("doi") or reference.get("isbn")
        citation = reference.get("citation")
        text = f"{citation} ({found_by})" if citation and found_by else found_by
        if text and text not in texts:
            texts.append(text)
    return "; ".join(texts)


def _unique(values: Iterable[Any]) -> list[str]:
    seen: list[str] = []
    for value in values:
        if value and str(value) not in seen:
            seen.append(str(value))
    return seen


def _mark_clause(marks: Sequence[dict]) -> str:
    """The evidence a row's one-structure marks give, in one clause."""
    names = _unique(mark["name"] for mark in marks)
    lists = _unique(mark["source"] for mark in marks)
    marked = f", as {', '.join(lists)} marks it" if lists else ""
    return (
        f"one plausible structure, {' or '.join(names)}{marked}, citing "
        f"{_cited(mark['reference'] for mark in marks)}"
    )


def _class_clause(entry: IonizationClass, notation: str) -> str:
    """The evidence a row's channel gives by its class, in one clause."""
    return (
        f"{entry.noun} of this formula: its channel, {notation}, says "
        f"{entry.group} ({_cited(r.record() for r in entry.references)})"
    )


def _structure(
    row: dict, ctx: LevelContext, evidence: str, lift: str, facts: list[dict]
) -> tuple[str, str, str]:
    """What the run's chemistry data says of a row at 4a: 2b, 3b or neither.

    :param row: The committed monoisotopic row, at 4a.
    :param ctx: What the pass reads of the run.
    :param evidence: The row's evidence line at 4a.
    :param lift: Its lift at 4a, kept where nothing lifts it.
    :param facts: The row's facts, which the facts read here are added to.
    :return: The level, its evidence line and its lift.
    """
    marks = one_structure_marks(row)
    notation = ctx.notation_by_id.get(str(row.get("ionization_mechanism_id")))
    entry = ionization_class(ctx.profile, notation)
    for mark in marks:
        facts.append(
            {
                **_fact(ONE_STRUCTURE, REFERENCE_IDENTITIES, str(mark["name"])),
                "source": mark["source"],
                "reference": mark["reference"],
            }
        )
    if entry is not None:
        facts.append(
            {
                **_fact(
                    "ionization_class", "resolved_profile", f"{notation}: {entry.group}"
                ),
                "entry": entry.record(),
            }
        )
    if marks:
        line = f"{_mark_clause(marks)}; {evidence}"
        if entry is not None:
            line += f"; it earns 3b too: {_class_clause(entry, str(notation))}"
        return LEVEL_2B, line, LIFT_2B
    if entry is not None:
        return LEVEL_3B, f"{_class_clause(entry, str(notation))}; {evidence}", LIFT_3B
    return LEVEL_4A, evidence, lift


def _tested_summary(tested: Sequence[dict], unlisted: int) -> str:
    """How many rivals each test put out, in one clause: the ones listed, and
    those not listed that their fit excludes (:func:`unlisted_out`)."""
    counts = Counter(entry["test"] for entry in tested if entry["test"] != OPEN)
    counts[TEST_MASS] += unlisted
    words = {
        TEST_MASS: "by mass",
        TEST_ISOTOPES: "by isotopes",
        TEST_SECOND_CHANNEL: "by a second channel",
    }
    parts = [
        f"{_count_word(counts[test])} {words[test]}"
        for test in (TEST_MASS, TEST_ISOTOPES, TEST_SECOND_CHANNEL)
        if counts[test]
    ]
    total = sum(counts.values())
    return f"{_plural(total, 'rival')} out: {', '.join(parts)}"


def _open_lift(row: dict, open_rivals: Sequence[dict], ctx: LevelContext) -> str:
    """What would exclude the rivals left open."""
    unmeasured = [entry for entry in open_rivals if "fit" not in entry]
    measured = [entry for entry in open_rivals if "fit" in entry]
    parts: list[str] = []
    if unmeasured:
        parts.append(LIFT_RIVALS_UNMEASURED)
    if measured:
        names = ", ".join(entry["formula"] for entry in measured[:3])
        if ctx.tof:
            parts.append(
                f"exclude {names}: a heavy-isotope twin one of them cannot make, "
                "or a second channel that co-varies with this one"
            )
        else:
            envelope = _provenance(row).get(PREDICTED_ENVELOPE)
            asked = (
                (envelope or {}).get("lines") if isinstance(envelope, dict) else None
            )
            if isinstance(envelope, dict) and not asked:
                parts.append(
                    f"more signal: the reading's isotope lines are under the file's "
                    f"detectability threshold, so none can exclude {names}"
                )
            else:
                parts.append(
                    f"exclude {names}: an isotope line one of them cannot make, or "
                    f"a second channel committing {row.get('assigned_formula')} and "
                    "not it"
                )
    return "; ".join(parts)


def _five_a(
    row: dict, tested: Sequence[dict], unlisted: int, unscored: int, ctx: LevelContext
) -> tuple[list[str], list[str]] | None:
    """5a's statement over a measured shortlist: its evidence clauses and its
    lifts, or None where every rival was tested and excluded.

    :param unlisted: The open rivals the row knows of and does not list, the
        unscored and the tied (:func:`unlisted_ties`) among them.
    :param unscored: Of those, the ones the formula search left unscored
        (:func:`unscored_rivals`).
    """
    open_rivals = [entry for entry in tested if entry["test"] == OPEN]
    if not open_rivals and not unlisted:
        return None
    clauses = []
    if open_rivals:
        named = ", ".join(entry["formula"] for entry in open_rivals[:3])
        more = len(open_rivals) - 3
        clauses.append(
            f"{_plural(len(open_rivals), 'rival')} left open: {named}"
            + (f" and {more} more" if more > 0 else "")
        )
    tied = unlisted_ties(row)
    past = unlisted - unscored - tied
    if tied:
        clauses.append(
            f"{_plural(tied, 'rival')} not listed, measured and within the tie "
            "margin of the reading's fit"
        )
    if past:
        clauses.append(
            f"{_plural(past, 'rival')} past the stored shortlist, not tested"
        )
    if unscored:
        clauses.append(
            f"{_plural(unscored, 'candidate')} of the formula search past its "
            f"limit of {ISOTOPE_CANDIDATE_LIMIT} per peak, not scored"
        )
    out = unlisted_out(row)
    if out or len(open_rivals) < len(tested):
        clauses.append(_tested_summary(tested, out))
    lifts = [
        _open_lift(row, open_rivals, ctx) if open_rivals else "",
        LIFT_UNLISTED_TIED if tied else "",
        LIFT_PAST_CAP_UNMEASURED if past else "",
        LIFT_UNSCORED if unscored else "",
    ]
    return clauses, [part for part in lifts if part]


def level_of(row: dict, own_lines: Sequence[dict], ctx: LevelContext) -> dict:
    """The level of one committed monoisotopic row (module docstring).

    :param row: The row.
    :param own_lines: Its committed isotopologue rows.
    :param ctx: What the pass reads of the run.
    :return: The record :data:`IDENTIFICATION_LEVEL` holds.
    """
    rivals, unlisted = shortlist(row)
    return engine_stated(_level(row, own_lines, ctx, rivals, unlisted))


def _level(
    row: dict,
    own_lines: Sequence[dict],
    ctx: LevelContext,
    rivals: list[Rival] | None,
    unlisted: int,
) -> dict:
    """:func:`level_of` over the row's shortlist (:func:`shortlist`)."""
    record: dict = {}
    evidence, lift, facts = _refuted(row)
    # What the rival tests found, recorded as the row's fact.
    tested = judge_rivals(row, rivals, own_lines, ctx) or []
    record["rivals"] = tested
    if unlisted:
        record["rivals_unlisted"] = unlisted
        tied = unlisted_ties(row)
        if tied:
            record[RIVALS_UNLISTED_TIED] = tied
    # 5a's statement, where the row earns it: rivals not measured, or ones
    # left open. Shown as the level unless the row also earns 5b, which goes
    # first; then it is named in the evidence line (the order, point 4).
    five_a: tuple[list[str], list[str]] | None = None
    if rivals is None:
        five_a = (["rivals not measured"], [LIFT_RIVALS_UNMEASURED])
    else:
        unscored = unscored_rivals(row)
        if unscored:
            record["rivals_unscored"] = unscored
        five_a = _five_a(row, tested, unlisted, unscored, ctx)
    unread, read_from = fact_of(row, UNREAD_LINE)
    if unread is not None:
        facts.append(_fact(UNREAD_LINE, read_from, unread.get("detail")))
        out = _tested_summary(tested, unlisted_out(row)) if tested else None
        five_a = unread_five_a(unread.get("detail"), five_a, out)
    if evidence:
        if five_a is not None:
            evidence.append(f"it earns 5a too: {'; '.join(five_a[0])}")
        return {
            **record,
            "level": LEVEL_5B,
            "evidence": "; ".join(evidence),
            "lift": "; ".join(lift),
            "facts": facts,
        }
    if rivals is None:
        return {
            **record,
            "level": LEVEL_5A,
            "evidence": "; ".join(five_a[0]),
            "lift": "; ".join(five_a[1]),
            "facts": [*facts, _fact("shortlist", MEASURED_SHORTLIST, "not measured")],
        }
    facts.append(
        _fact(
            "shortlist",
            RIVAL_SET,
            f"{len(rivals)} rival{'s' if len(rivals) != 1 else ''} listed"
            + (f", {unlisted} unlisted" if unlisted else ""),
        )
    )
    for entry in tested:
        if entry["test"] != OPEN:
            facts.append(_fact(entry["test"], entry["record"], entry["formula"]))
    level, split, split_lift, split_fact = _split(row, ctx)
    if five_a is not None:
        return {
            **record,
            "level": LEVEL_5A,
            "evidence": "; ".join(five_a[0]),
            "lift": "; ".join(five_a[1]),
            "facts": facts,
            SPLIT: {
                "level": level,
                "evidence": split,
                "lift": split_lift,
                "fact": split_fact,
            },
        }
    facts.append(split_fact)
    excluded = (
        _tested_summary(tested, unlisted_out(row))
        if tested
        else "no rival on the measured shortlist"
    )
    evidence = f"{excluded}; {split}"
    if level == LEVEL_4A:
        # A structure is said only of a pinned neutral formula (step 5.8b).
        level, evidence, split_lift = _structure(row, ctx, evidence, split_lift, facts)
    return {
        **record,
        "level": level,
        "evidence": evidence,
        "lift": split_lift,
        "facts": facts,
    }


def inherited_level(owner_level: dict | None, owner_id: str) -> dict:
    """An isotopologue row's level: its owner's, said to be."""
    if not isinstance(owner_level, dict):
        return {
            "level": LEVEL_5A,
            "evidence": "an isotopologue whose monoisotopic row the run does not record",
            "lift": "assign the sample again",
            "inherited_from": owner_id or None,
        }
    return engine_stated(
        {
            "level": owner_level.get("level"),
            "evidence": owner_level.get("evidence"),
            "lift": owner_level.get("lift"),
            "inherited_from": owner_id,
        }
    )


def hand_level(row: dict) -> dict:
    """The level of a row no stage of its run elected: one a person assigned
    by hand, or one a batch pass rewrote as the listed compound its batch
    decided present (``known_species.listed_species_row``).

    What the mapping can state of such a formula: 5b where its lines
    (``line_facts.ask_lines``, which curation asks) or its plausibility
    refute it, else 5a with its rivals not measured, since no shortlist of the
    run was competed against it. A hand isotopologue states no level of its
    own: it shows its M0's once linked under the run's M0 of its compound
    (``hand_lines``), and until then the level of a line with no M0.

    :param row: The row: its ``role``, ``source``, ``assigned_formula`` and
        ``provenance``.
    :return: The record :data:`IDENTIFICATION_LEVEL` holds.
    """
    if row.get("role") == ROLE_ISO_CHILD:
        return inherited_level(None, "")
    return level_of(row, [], LevelContext(neutral_channels={}, notation_by_id={}))


def apply_levels(
    assignments: Iterable[dict],
    *,
    notation_by_id: dict[str, str] | None = None,
    instrument_type: str | None = None,
    context: ChemistryContext | None = None,
    lines: SpectrumLines | None = None,
    tiering: dict | None = None,
    resolution: Callable[[float], float] | None = None,
    profile: ReagentProfile | None = None,
) -> dict:
    """Give every committed row of a run its identification level.

    Runs once the ledger is finished: after the passes that judge it and after
    step 4.15's measurement of the untargeted winners' shortlists, which the
    level reads. Writes provenance alone; no tier, role or formula moves.

    :param assignments: The run's rows, mutated in place; rows that commit no
        formula are left untouched.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param instrument_type: The run's instrument class; on ``"tof"`` a second
        channel excludes no rival.
    :param context: The run's chemistry context, whose priors an open rival is
        named as held by.
    :param lines: The sample's peaks, which a rival's own lines are asked of.
    :param tiering: The run's tiering record, whose absent-line gate the
        rivals' lines are asked at (``line_reading.LineGate.from_record``).
    :param resolution: The file's resolving power as a function of m/z.
    :param profile: The run's reagent profile, whose class table says the
        functional group a channel implies (3b).
    :return: What the run records: the mapping version, the count per level of
        the monoisotopic rows and of the isotopologue rows, and how many rows
        had no measured shortlist, at whichever level they show.
    """
    notation_by_id = notation_by_id or {}
    rows = [row for row in assignments if row.get("assigned_formula")]
    m0 = [row for row in rows if row.get("role") == ROLE_M0]
    ctx = LevelContext(
        neutral_channels=channels_by_neutral(m0, notation_by_id),
        notation_by_id=notation_by_id,
        tof=instrument_type == "tof",
        context=context,
        lines=lines,
        gate=LineGate.from_record(tiering) if tiering is not None else None,
        resolution=resolution,
        profile=profile,
    )
    lines_of = isotope_lines(rows)
    levels: Counter = Counter()
    unmeasured = 0
    by_id: dict[str, dict] = {}
    for row in m0:
        row_id = str(row.get("peak_assignment_id"))
        rivals, unlisted = shortlist(row)
        record = engine_stated(
            _level(row, lines_of.get(row_id, []), ctx, rivals, unlisted)
        )
        _provenance(row)[IDENTIFICATION_LEVEL] = record
        row[LEVEL_COLUMN] = record["level"]
        by_id[row_id] = record
        levels[record["level"]] += 1
        # Whatever level it shows: a refuted row may lack one too.
        unmeasured += rivals is None
    inherited: Counter = Counter()
    for row in rows:
        if row.get("role") != ROLE_ISO_CHILD:
            continue
        owner_id = str(row.get("owner_peak_assignment_id") or "")
        record = inherited_level(by_id.get(owner_id), owner_id)
        _provenance(row)[IDENTIFICATION_LEVEL] = record
        row[LEVEL_COLUMN] = record["level"]
        inherited[record["level"]] += 1
    return {
        "level_rules_version": LEVEL_RULES_VERSION,
        "levels": {level: levels[level] for level in LEVELS if levels[level]},
        "isotopologue_levels": {
            level: inherited[level] for level in LEVELS if inherited[level]
        },
        "rivals_not_measured": unmeasured,
    }


def members_level(counts: dict[str, int] | None) -> str | None:
    """The level stated of most of a batch peak's members.

    The batch ledger's members' split beside the batch's own level, and the
    rule the batch's level is read by (step 5.8c, ``batch_level``): of the
    members stated a level of the consensus formula, the level the most of
    them carry. A tie reads as the level further down the scale
    (:data:`LEVELS`), so a batch peak is never shown at more than most of its
    members hold.

    :param counts: Level -> how many such members carry it.
    :return: The level, or None where no member states one.
    """
    stated = {
        level: count
        for level, count in (counts or {}).items()
        if is_level(level) and count > 0
    }
    if not stated:
        return None
    return max(stated, key=lambda level: (stated[level], LEVELS.index(level)))


def level_lines(provenance: dict | None) -> dict:
    """The two lines every surface shows beside a row's level.

    :param provenance: The row's stored provenance.
    :return: ``level_evidence`` and ``level_lift``, each None where the row
        carries no level of the scale (an unassigned peak, a reagent or
        artifact row, a row from before the level, an imported row).
    """
    block = (provenance or {}).get(IDENTIFICATION_LEVEL)
    if not isinstance(block, dict) or not is_level(block.get("level")):
        return {"level_evidence": None, "level_lift": None}
    return {
        "level_evidence": block.get("evidence"),
        "level_lift": block.get("lift"),
    }


def level_fields(level: Any, provenance: dict | None) -> dict:
    """The three fields of a row's level, as the exports carry them.

    :param level: The row's ``level`` column.
    :param provenance: The row's stored provenance.
    :return: ``level``, ``level_evidence`` and ``level_lift``; all None where
        the column holds no level of the scale.
    """
    if not is_level(level):
        return {"level": None, "level_evidence": None, "level_lift": None}
    return {"level": level, **level_lines(provenance)}
