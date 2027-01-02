"""What a reader may state of a committed row: its identification level.

The level is the one statement of confidence a user sees (decision 39), on
peaky's scale and by peaky's rules (decision 40, MAS-1633): the codes are
``level_scale``'s, the rules ``level_rules``'s, the inputs read off the facts
a run records ``level_inputs``'s (``docs/dev/assignment_levels.md``). This
module gives a sample's run its levels: each committed monoisotopic row is
one pooled pair of one file alone, levelled by the rules from its own facts
and its run's records; an isotopologue row shows its owner's level; a row no
stage of its run elected (a person's, a batch's listed species) is a
record-made row, the ion formula at best. The level and the tier read the
facts and never each other (``tooling/structure.py`` fails a module of one
that imports one of the other), and the level moves no tier, role, member or
claim.

Each row records its level under :data:`IDENTIFICATION_LEVEL`
(``level_rules.Level.record``): the ``level`` (a code, a bucket, or None
where the sample has no calibrated window), the ``claim`` it lets a reader
make, ``evidence`` and ``lift``, the contract's columns ``ion_only_why``,
``fact_kind`` and ``fact_family``, the competitors left, the reasons of a 5b
and the ceilings of a 5a, the split and the name universe's verdict, and the
rules' version. Its ``rivals`` are its competitors, each with the test that
put it out or ``open``, as the inspector lists them. The run records the
rules' version and the count per level beside its tiering record, under a key
of its own (:data:`LEVEL_SUMMARY`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.claims import REVIEW_LEVEL
from mascope_backend.api.new.peak_assignments.level_inputs import (
    RunFacts,
    missing_facts,
    run_facts,
    sample_pair,
)
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    RULES_VERSION,
    Level,
    Options,
    decide,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    LEVELS_KEY,
    ROLE_ISO_CHILD,
    ROLE_M0,
    SOURCE_MANUAL,
)


#: The rules' version, recorded on the run beside the tier rule set, as
#: ``level_rules_version`` (``level_rules.RULES_VERSION``).
LEVEL_RULES_VERSION = RULES_VERSION

#: The provenance key a committed row's level is recorded under.
IDENTIFICATION_LEVEL = "identification_level"

#: The key the run's record keeps the level pass's summary under, beside its
#: tiering record (``row_terms.LEVELS_KEY``). A run from before MAS-1650 keeps
#: it inside the tiering record, under the same key; a reader takes that where
#: this one is missing.
LEVEL_SUMMARY = LEVELS_KEY

#: The row's column the level alone is stored in (``PeakAssignment.level``),
#: beside its tier, for the ledgers to filter and count on: a code of the
#: scale or a bucket.
LEVEL_COLUMN = "level"

#: The scale's codes, best first (``level_scale.LEVEL_ORDER``): what a row, an
#: import or a claim may state. The two buckets sit beside them.
LEVELS = scale.LEVEL_ORDER

#: The codes this engine states (``level_scale.ENGINE_LEVELS``); every record
#: this module writes is checked against them and the buckets
#: (:func:`engine_stated`).
ENGINE_LEVELS = scale.ENGINE_LEVELS

LEVEL_2C = scale.LEVEL_2C
LEVEL_3C = scale.LEVEL_3C
LEVEL_4A = scale.LEVEL_4A
LEVEL_4B = scale.LEVEL_4B
LEVEL_4C = scale.LEVEL_4C
LEVEL_5A = scale.LEVEL_5A
LEVEL_5B = scale.LEVEL_5B

#: What an isotopologue whose monoisotopic row the run does not record says.
ORPHAN_LINE = "an isotopologue whose monoisotopic row the run does not record"


def is_level(value: Any) -> bool:
    """Whether a value is a code of the scale (``level_scale.LEVEL_ORDER``)."""
    return scale.is_level(value)


def is_stated(value: Any) -> bool:
    """Whether a value is what a row's level column may hold: a code of the
    scale or one of its two buckets."""
    return scale.is_stated(value)


def engine_stated(record: dict) -> dict:
    """A level record as the engine may write it: a code the engine states,
    a bucket, or no level; never level 1, 3a or any code only a review
    reaches.

    :raises ValueError: On any other code: an engine path that reached one
        would state evidence no run recorded.
    """
    level = record.get("level")
    if level is None or scale.is_bucket(level) or level in ENGINE_LEVELS:
        return record
    if level == REVIEW_LEVEL:
        raise ValueError(
            "Level 1 is a person's claim in review; no engine path states it"
        )
    raise ValueError(f"The engine states no level {level!r}: no rule gives it")


def _rivals(level: Level, pair: Any) -> list[dict]:
    """The pair's competitors as the inspector lists a level's rivals: each
    with the test that put it out, or ``open``."""
    found = []
    left = set(level.competitors_left)
    for competitor in getattr(pair, "competitors", ()):
        if not competitor.counted:
            continue
        test = (
            "open"
            if competitor.name in left
            else (
                "isotopes"
                if competitor.excluded_by in ("a", "b", "c", "k")
                else "series"
            )
        )
        found.append(
            {
                "formula": competitor.name,
                "ion_formula": competitor.ion,
                "record": "peak_facts.competitors",
                "test": test,
                **(
                    {"detail": f"test ({competitor.excluded_by})"}
                    if competitor.excluded_by
                    else {}
                ),
            }
        )
    return found


def level_record(level: Level, pair: Any = None) -> dict:
    """The record a row's ``provenance.identification_level`` holds."""
    record = level.record()
    if pair is not None:
        record["rivals"] = _rivals(level, pair)
    return engine_stated(record)


def inherited_level(owner_level: Optional[dict], owner_id: str) -> dict:
    """An isotopologue row's level: its owner's, said to be; none where the
    run records no monoisotopic row of it (peaky's isotope children carry no
    level of their own)."""
    if not isinstance(owner_level, dict):
        return {
            "level": None,
            "claim": scale.CLAIM_TENTATIVE,
            "evidence": f"no level: {ORPHAN_LINE}",
            "lift": "assign the sample again",
            "rules_version": RULES_VERSION,
            "inherited_from": owner_id or None,
        }
    # Copied, not stated: the owner's record was stated already, by the
    # engine or on an older scale, and an isotopologue only shows it. The
    # rules' version goes with it. A record of the older scale has none, and a
    # re-level keeps the record that lacks it apart (:data:`BEFORE`).
    claim = owner_level.get("claim")
    version = owner_level.get("rules_version")
    return {
        "level": owner_level.get("level"),
        **({"claim": claim} if claim else {}),
        "evidence": owner_level.get("evidence"),
        "lift": owner_level.get("lift"),
        **({"rules_version": version} if version is not None else {}),
        "inherited_from": owner_id,
    }


#: Where a row keeps the level it stated on an older scale, beside the one this
#: build derives, so nothing a run stated is lost (``relevel``).
BEFORE = "identification_level_before"


def of_an_older_scale(record: Any) -> bool:
    """Whether a row's level record is of the scale before peaky's: it names no
    rules' version, as every record of this scale does."""
    return isinstance(record, dict) and record.get("rules_version") is None


def keep_older_scale_apart(row: Any) -> None:
    """Take a level of an older scale off a row that reads again what it read
    before a person's edit (``row_archive.put_back``) or a batch's claim
    (``batch_known_species.restore_row``): the state was kept on the day, and
    that day may be before this scale. The level goes to :data:`BEFORE`, where a
    re-level keeps one, and the row states none until its sample is assigned
    again.

    :param row: The row, its columns and its provenance put back; written into.
    """
    provenance = row.provenance if isinstance(row.provenance, dict) else {}
    record = provenance.get(IDENTIFICATION_LEVEL)
    if not of_an_older_scale(record):
        return
    row.provenance = {
        **provenance,
        IDENTIFICATION_LEVEL: {
            "level": None,
            "claim": scale.CLAIM_TENTATIVE,
            "evidence": "no level: put back with a level of an earlier scale",
            "lift": "assign the sample again",
            "rules_version": RULES_VERSION,
        },
        BEFORE: record,
    }
    row.level = None


#: What a record-made row whose competitors no run enumerated reads.
HAND_UNENUMERATED = (
    "5a: competitors not enumerated: no run of the sample measured this "
    "row's peak against its calibrated window"
)


def hand_level(row: dict, run: Optional[RunFacts] = None) -> dict:
    """The level of a row no stage of its run elected: one a person assigned
    by hand, or one a batch pass rewrote as the listed compound its batch
    decided present (``known_species.listed_species_row``).

    A record-made row (§3.2): levelled as one file alone, ion-only, so the
    ion formula (4c) at best, where its run's facts reach it; where no run
    enumerated its competitors, 5a, since the level does not assume an
    exclusion it did not see. A hand isotopologue shows its M0's once linked
    under it (``hand_lines``), and until then no level.

    :param row: The row: its ``role``, ``assigned_formula``,
        ``ion_formula``, mechanism and ``provenance``.
    :param run: Its run's facts (``level_inputs.recorded_facts``), or None
        where no run of this engine holds it.
    """
    if row.get("role") == ROLE_ISO_CHILD:
        return inherited_level(None, "")
    run = run or RunFacts()
    pair = sample_pair(row, run, record_made=True)
    if run.instrument_class is None or "competitors" not in (
        (row.get("provenance") or {}).get("peak_facts") or {}
    ):
        level = decide(pair)
        if level.level in (scale.LEVEL_5B, scale.REAGENT, scale.NOT_ASSESSED):
            return level_record(level)
        return engine_stated(
            {
                "level": scale.LEVEL_5A,
                "claim": scale.CLAIM_TENTATIVE,
                "evidence": HAND_UNENUMERATED,
                "lift": (
                    "its competitors enumerated in the sample's calibrated "
                    "window: assign the sample again with the formula among "
                    "the run's readings"
                ),
                "rules_version": RULES_VERSION,
                "scale": f"peaky {scale.SCALE_RELEASE}",
                "ion_only_why": "",
                "fact_kind": "",
                "fact_family": "",
                "competitors_left": [],
            }
        )
    return level_record(decide(pair), pair)


def apply_levels(
    assignments: Iterable[dict],
    *,
    notation_by_id: Optional[Mapping[str, str]] = None,
    measurement_model: Optional[dict] = None,
    profile_name: Optional[str] = None,
    level_space: Optional[dict] = None,
    options: Options = FINAL_RUN,
) -> dict:
    """Give every committed row of a sample's run its identification level.

    Runs once the ledger is finished and its facts recorded (the level stage
    records the split, the amine facts, the level space with each row's
    competitors and the isotope lines with the tests over them first). Writes
    provenance and the level column alone; no tier, role or formula moves.

    :param assignments: The run's rows, mutated in place; rows that commit no
        formula are left untouched.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param measurement_model: The run's measurement model record: its
        ``instrument_class`` and its ``calibrated_window``.
    :param profile_name: The run's reagent profile's name.
    :param level_space: The run's level space record, which its splits are
        judged in (``level_competitors.record_level_space``).
    :param options: The level options.
    :return: What the run records: the rules' version and the scale, the
        options, the count per level and bucket of the monoisotopic rows and
        of the isotopologue rows, the rows with no level, and the facts the
        rules read that the run did not record, where any is missing (then
        the run is marked for a re-run, ``needs_rerun``).
    """
    notation_by_id = notation_by_id or {}
    rows = [row for row in assignments if row.get("assigned_formula")]
    m0 = [row for row in rows if row.get("role") == ROLE_M0]
    run = run_facts(
        rows,
        notation_by_id=notation_by_id,
        measurement_model=measurement_model,
        profile_name=profile_name,
        level_space=level_space,
    )
    return level_rows(rows, run, options=options, m0=m0)


def level_rows(
    rows: list[dict],
    run: RunFacts,
    *,
    options: Options = FINAL_RUN,
    m0: Optional[list[dict]] = None,
) -> dict:
    """Level a run's committed rows from their stored facts
    (:func:`apply_levels`); also what a re-level reads (``relevel``).

    A row the rules cannot read (a fact missing from its run's record) is
    levelled none, and the run's summary names what is missing: a re-run
    records it. A row no stage of the run elected lacks none: its run never
    enumerated its competitors, which is what it reads (:func:`hand_level`).
    Nothing is relabelled.
    """
    m0 = m0 if m0 is not None else [r for r in rows if r.get("role") == ROLE_M0]
    levels: Counter = Counter()
    missing: Counter = Counter()
    unlevelled = 0
    by_id: dict[str, dict] = {}
    for row in m0:
        row_id = str(row.get("peak_assignment_id"))
        if _record_made(row):
            record = hand_level(row, run)
        elif lacking := missing_facts(row, run):
            missing.update(lacking)
            record = {
                "level": None,
                "claim": scale.CLAIM_TENTATIVE,
                "evidence": "no level: its run did not record "
                + ", ".join(lacking)
                + ", which the level's rules read",
                "lift": "assign the sample again, so its run records the facts",
                "rules_version": RULES_VERSION,
                "scale": f"peaky {scale.SCALE_RELEASE}",
                "needs_rerun": True,
            }
        else:
            pair = sample_pair(row, run)
            record = level_record(decide(pair, options), pair)
        _provenance(row)[IDENTIFICATION_LEVEL] = record
        row[LEVEL_COLUMN] = record["level"]
        by_id[row_id] = record
        if record["level"] is None:
            unlevelled += 1
        else:
            levels[record["level"]] += 1
    inherited: Counter = Counter()
    for row in rows:
        if row.get("role") != ROLE_ISO_CHILD:
            continue
        owner_id = str(row.get("owner_peak_assignment_id") or "")
        record = inherited_level(by_id.get(owner_id), owner_id)
        _provenance(row)[IDENTIFICATION_LEVEL] = record
        row[LEVEL_COLUMN] = record["level"]
        if record["level"] is not None:
            inherited[record["level"]] += 1
    order = (*LEVELS, *scale.BUCKETS)
    summary: dict[str, Any] = {
        "level_rules_version": RULES_VERSION,
        "scale": f"peaky {scale.SCALE_RELEASE}",
        "options": options.record(),
        "levels": {level: levels[level] for level in order if levels[level]},
        "isotopologue_levels": {
            level: inherited[level] for level in order if inherited[level]
        },
        "unlevelled": unlevelled,
    }
    if missing:
        summary["needs_rerun"] = True
        summary["missing_facts"] = dict(sorted(missing.items()))
    return summary


#: The provenance key a batch pass's listed-species rewrite leaves on a row
#: (``reagent_pass.REASON_BATCH_KNOWN_SPECIES``).
BATCH_KNOWN_SPECIES = "batch_known_species"


def _record_made(row: dict) -> bool:
    """Whether no stage of the run elected the row: a person's row, or one a
    batch pass rewrote as the listed compound its batch decided present. A row
    that read the compound already is its run's: the batch lifted its tier, and
    its record names that tier alone (``known_species.listed_species_row``)."""
    if row.get("source") == SOURCE_MANUAL:
        return True
    provenance = row.get("provenance")
    listed = (
        provenance.get(BATCH_KNOWN_SPECIES) if isinstance(provenance, dict) else None
    )
    if not isinstance(listed, dict):
        return False
    read_as = listed.get("read_as")
    return not isinstance(read_as, dict) or "formula" in read_as


def members_level(counts: Optional[dict[str, int]]) -> Optional[str]:
    """The level stated of most of a batch peak's members.

    Of the members stated a level of the consensus formula, the level the
    most of them carry; a tie reads as the level further down the scale
    (:data:`LEVELS`), so a reading is never shown at more than most of its
    members hold. A bucket counts as no level.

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


def level_lines(provenance: Optional[dict]) -> dict:
    """The two lines every surface shows beside a row's level.

    :param provenance: The row's stored provenance.
    :return: ``level_evidence`` and ``level_lift``, each None where the row
        carries no level of the scale or bucket (an unassigned peak, a
        reagent or artifact row, an imported row).
    """
    block = (provenance or {}).get(IDENTIFICATION_LEVEL)
    if not isinstance(block, dict) or not scale.is_stated(block.get("level")):
        return {"level_evidence": None, "level_lift": None}
    return {
        "level_evidence": block.get("evidence"),
        "level_lift": block.get("lift"),
    }


#: The contract's columns a row's level record carries (``level_scale``).
CONTRACT_COLUMNS = ("ion_only_why", "fact_kind", "fact_family")


def contract_columns(provenance: Optional[dict]) -> dict:
    """The contract's columns of a row's level: ``ion_only_why``,
    ``fact_kind`` and ``fact_family``, each None where the record holds none
    (a row levelled before the rules wrote them, or not at all)."""
    block = (provenance or {}).get(IDENTIFICATION_LEVEL)
    if not isinstance(block, dict):
        return dict.fromkeys(CONTRACT_COLUMNS)
    return {key: block.get(key) or None for key in CONTRACT_COLUMNS}


def level_fields(level: Any, provenance: Optional[dict]) -> dict:
    """The fields of a row's level, as the exports carry them.

    :param level: The row's ``level`` column.
    :param provenance: The row's stored provenance.
    :return: ``level``, ``level_evidence`` and ``level_lift``, and the
        contract's columns; all None where the column holds no level of the
        scale and no bucket.
    """
    if not scale.is_stated(level):
        return {
            "level": None,
            "level_evidence": None,
            "level_lift": None,
            **dict.fromkeys(CONTRACT_COLUMNS),
        }
    return {"level": level, **level_lines(provenance), **contract_columns(provenance)}


__all__ = [
    "BEFORE",
    "CONTRACT_COLUMNS",
    "ENGINE_LEVELS",
    "IDENTIFICATION_LEVEL",
    "LEVELS",
    "LEVEL_COLUMN",
    "LEVEL_RULES_VERSION",
    "LEVEL_SUMMARY",
    "apply_levels",
    "contract_columns",
    "engine_stated",
    "hand_level",
    "inherited_level",
    "is_level",
    "is_stated",
    "keep_older_scale_apart",
    "level_fields",
    "level_lines",
    "level_record",
    "level_rows",
    "members_level",
    "of_an_older_scale",
]
