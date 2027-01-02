"""Known species decided once for the batch: step 4.2's seventh rider (4.2h).

Each file's run decides on its own whether a known species is there - an ion
of the source's own library, or a compound a reference list tags as
background (the cyclic siloxanes first) - so a species present across a batch
is claimed in some files and read as an analyte, or left unread, in the
others. "Decide known species" pools each species' evidence over the files of
its partition and decides it once (``mascope_tools.composition.known_species``):

1. **The species.** A batch peak, monoisotopic and no other's isotope line,
   is a library species where a sample's pre-pass claimed it as an ion of the
   library (a reagent row with no formula and no owner, of any family but a
   fragment, which only its parent's commit in the same file licenses), and a
   listed species where its registry holds a formula a list tags
   ``background``. A file's own test held where its run claimed the ion, or
   read the listed formula at candidate or better - on its own, not on the
   batch's word: a member whose row a decision rewrote, or a run claimed on
   the batch's decision, is the batch's, and so is one with no row to say
   so that the decision before read as the batch's (the record keeps the
   samples it read as their own), or that the batch's water ladder claimed
   as a rung in one segment (its record names the samples,
   ``batch_water_ladder``). The evidence never feeds on its claims.
2. **The verdict.** Present where the species' peak is in two files or more,
   in half the partition's files or more, and one file's own test held;
   absent where it is in enough files and no file's test held; unpooled where
   it is in too few, each file then keeping its own reading.
3. **The claim.** Where a species is present, its member in every file is
   rewritten as the species - a library ion's as the pre-pass writes its claim
   (``reagent_pass.batch_species_row``), the ion's isotope lines with it; a
   listed compound's as the list's reading, at candidate: the file's own lines
   did not commit it, the batch's files say it is there - and so is the
   sample's own in-app row on that peak. A file is kept as it is where a
   person assigned the peak there, where the workspace's target library named
   it, where the peak is another ion's isotope line or another source ion's
   claim, where the file's reading carries isotope lines of its own - for a
   listed compound any, for a library ion one it cannot have (a 13C line
   under a carbon-free ion). An imported run's rows are another engine's
   record and are never rewritten. A curated batch peak is never claimed, and
   neither is one whose files the claim may take would not turn its vote.
   Where the fold split a species' trace over two batch peaks, the one in
   the most files claims it, and keeps a file that reads it on the other.
4. **The record.** Every species read carries ``provenance.known_species``
   (``batch_peaks.KNOWN_SPECIES_KEY``): the species, the verdict and its
   evidence, the co-variation of its trace with its core (display-only, as
   the co-variation reading is, decision 35), what the claim wrote, the files
   it kept with each one's reading, and the files whose own claim stands
   against a verdict that is not present - a file's reading is recorded, never
   silently overridden. Each rewritten member's earlier state is kept in it,
   and each rewritten row says what it read. The run's summary counts per
   partition and lists the species.

A sample's next run takes the batch's word for both (``batch_decisions``,
MAS-985). It claims a library ion where its own reagent pass did not, after
Stage A and the search and by the keep rules the claim here takes a member by
(``known_species.claim_keeps``, ``batch_decisions.claim_source_ions``,
MAS-1089), so a sample this claim keeps its next run keeps too; and its
elect stage elects a listed compound on its peak by the rules the claim here
takes a member by (``batch_decisions.elect_listed``), naming the decision; a
run that commits the compound on its own names none, and stays its file's own
test of the next decision.

The reading runs outside the fold lock (and off the event loop) and the
writes under it, a chunk of species per transaction, each species' files
read again as the ledger stands then.

Design: ``docs/dev/assignment_quality_plan.md``, step 4.2, the seventh rider.
"""

from __future__ import annotations

import asyncio
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from sqlalchemy import or_, select

from mascope_backend.api.lib.api_features import api_controller_background_task
from mascope_backend.api.new.peak_assignments.batch_line_claims import (
    ROW_BEFORE_KEY,
    ROW_KEPT_HAND_LINE,
    claim_lines,
    kept_by_claim,
    with_row_before,
)
from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peaks import (
    KNOWN_SPECIES_KEY,
    MARK_KNOWN_SPECIES,
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_REAGENT,
    batch_mark_of,
    candidate_index,
    is_isotope_line,
    known_species_record_of,
    manual_pin_of,
    mark_member,
    member_state,
    mz_from_delta,
    reading_of,
    resolve_candidate,
    restore_marked,
    role_code,
    role_name,
    standing_co_variation_record,
    tier_code,
    tier_name,
    vote_consensus,
    water_ladder_record_of,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    _recompute_consensus,
)
from mascope_backend.api.new.peak_assignments.batch_runs import (
    ACTION_KNOWN_SPECIES,
    in_batch_run,
    touch_ledger,
)
from mascope_backend.api.new.peak_assignments.batch_shared_readings import (
    mark_shared_readings,
)
from mascope_backend.api.new.peak_assignments.hand_lines import (
    decides_own_peak,
    link_put_back,
)
from mascope_backend.api.new.peak_assignments.identification_level import (
    keep_older_scale_apart,
)
from mascope_backend.api.new.peak_assignments.known_species import (
    _COMMITTED,
    ALREADY,
    KEPT_HAND_ASSIGNED,
    KEPT_ON_TWIN,
    LISTED_CLAIM_TIER,
    Member,
    Partition,
    Species,
    _registry_exemplar,
    claim_keeps,
    listed_species_row,
    member_reading,
    partition_of,
)
from mascope_backend.api.new.peak_assignments.reagent_pass import (
    REASON_BATCH_KNOWN_SPECIES,
    REASON_BATCH_WATER_LADDER,
    BatchSpecies,
    batch_species_row,
)
from mascope_backend.api.new.peak_assignments.relevel import in_app_levels
from mascope_backend.api.new.peak_assignments.row_terms import (
    SOURCE_MANUAL,
    SOURCE_REAGENT,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    PeakAssignment,
    async_session,
)
from mascope_tools.composition.coherence import read_pair
from mascope_tools.composition.known_species import (
    KIND_LIBRARY,
    KIND_LISTED,
    PooledEvidence,
    SpeciesVerdict,
    decide_known_species,
    thresholds,
)
from mascope_tools.composition.reagents import (
    FAMILY_CALIBRANT,
    FAMILY_FRAGMENT,
    FAMILY_REAGENT,
    FRAGMENT_LADDERS,
    REAGENT_CLUSTERS,
    ReagentCluster,
    ion_mz,
)


#: The tag a reference list marks a compound the batch may decide as
#: background with (``listing.reference_listing``'s ``tags``).
BACKGROUND_TAG = "background"


#: A file whose own claim stands against a verdict that is not present.
OWN_CLAIM = "own_claim"
#: A file that reads the species on an earlier decision's word, against a
#: verdict that is not present now.
BATCH_CLAIM = "batch_claim"

#: Why a species decided present was not claimed: its batch peak is pinned
#: by hand; the files the claim may take would not turn its vote; its batch
#: peak's readings moved between the reading and the write; another batch
#: peak of its trace claims it (:func:`settle_twins`).
HELD_CURATED = "curated"
HELD_VOTE = "vote_holds"
HELD_MOVED = "moved"
HELD_TWIN = "twin"

#: The species a run's summary lists at most; the counts are whole, and every
#: species carries its record on the ledger.
MAX_LISTED = 500

#: The files a record lists with their readings at most; its counts are whole.
MAX_RECORDED_FILES = 50

#: Species written per transaction under the fold lock.
WRITE_CHUNK = 50

#: Rows read per statement (asyncpg refuses more than 32767 bind parameters).
ROW_READ_CHUNK = 5000

#: Why a rewritten member's sample row was left as it was: no row is linked
#: (a sample folded without a run, or its run pruned), or the run is an
#: import, another engine's record. A hand line is kept too
#: (``batch_line_claims.ROW_KEPT_HAND_LINE``).
ROW_KEPT_NO_ROW = "no_row"
ROW_KEPT_IMPORTED = "imported"


def trace_centre(anchor_mz: float, members: Iterable[Any]) -> float:
    """The m/z an anchor's members sit at: the median of theirs, the anchor's
    own where it has none."""
    mzs = [member.mz for member in members]
    return statistics.median(mzs) if mzs else anchor_mz


#: (sample, batch peak) -> the isotope labels of the members of the sample
#: that name the batch peak as the owner of their line.
Carrying = dict[tuple[str, str], tuple[Optional[str], ...]]


def carrying_of(
    lines: Iterable[tuple[str, Optional[str], Optional[str]]],
) -> Carrying:
    """:data:`Carrying` from (sample, owner batch peak, isotope label) per
    member; a member naming no owner is no line."""
    found: dict[tuple[str, str], list[Optional[str]]] = defaultdict(list)
    for sample, owner, label in lines:
        if owner:
            found[(sample, owner)].append(label)
    return {key: tuple(labels) for key, labels in found.items()}


@dataclass
class Row:
    """One batch peak and its members, sample -> member."""

    anchor: Any
    members: dict[str, Member] = field(default_factory=dict)

    @property
    def batch_peak_id(self) -> str:
        return self.anchor.batch_peak_id


@dataclass
class Decision:
    """One species, decided.

    :ivar samples: Sample -> None where the claim rewrites it, :data:`ALREADY`
        where it already reads the species (on its file's own test or on the
        batch's word: ``own`` says which), else why it is kept; filled for a
        present species only.
    :ivar held: Why a present species was not claimed; None where it was or
        where it is not present.
    :ivar own: The samples whose file's own test held (:func:`own_tests`), as
        the members stood when it was decided.
    :ivar twins: The other batch peaks of the species' trace in its
        partition, for the one that claims it (:func:`settle_twins`).
    :ivar twin_of: The batch peak that claims the species, for a twin held
        for it (:data:`HELD_TWIN`); ``twin_of_mz`` its trace's centre, which
        the ledger's mark names.
    """

    row: Row
    species: Species
    verdict: SpeciesVerdict
    samples: dict[str, Optional[str]] = field(default_factory=dict)
    own: list[str] = field(default_factory=list)
    held: Optional[str] = None
    co_variation: Optional[dict] = None
    twins: list[str] = field(default_factory=list)
    twin_of: Optional[str] = None
    twin_of_mz: Optional[float] = None

    @property
    def claims(self) -> bool:
        """Whether the decision writes the species into any member."""
        return (
            self.verdict.present
            and self.held is None
            and any(decision is None for decision in self.samples.values())
        )

    def to_json(self) -> dict:
        """The species as a run's summary lists it."""
        entry = {
            "batch_peak_id": self.row.batch_peak_id,
            "mz": round(trace_centre(self.row.anchor.mz, self.row.members.values()), 6),
            **self.species.to_json(),
            **self.verdict.to_json(),
            "claimed": sum(1 for d in self.samples.values() if d is None),
            "kept": sum(
                1 for d in self.samples.values() if d is not None and d != ALREADY
            ),
        }
        if self.held is not None:
            entry["held"] = self.held
        return entry


@dataclass
class Plan:
    """What the reading found, before anything is written."""

    decisions: list[Decision] = field(default_factory=list)
    counts: dict[Partition, dict] = field(default_factory=dict)


#: The counts a partition keeps, and the run's summary sums.
_COUNTS = (
    "species",
    "library",
    "listed",
    "present",
    "absent",
    "unpooled",
    "held",
    "claimed",
)


def _empty_counts() -> dict:
    return {key: 0 for key in _COUNTS}


# --- the reading (pure) ---------------------------------------------------------


def _signed(formula: str, charge: int) -> str:
    """An ion's formula written with its charge, as a row spells it."""
    return formula + ("+" * charge if charge > 0 else "-" * -charge)


#: Every fragment ion a profile's source makes of an analyte, by its formula
#: written with its charge. A sample folded without a run links no row whose
#: claim says it was a fragment's, so the ion says it instead: a fragment is
#: claimed only where its parent is committed in the same file, which a batch
#: cannot pool.
FRAGMENT_IONS = frozenset(
    _signed(fragment.formula, fragment.charge)
    for ladders in FRAGMENT_LADDERS.values()
    for ladder in ladders
    for fragment in ladder.fragments
)

#: Every ion of a profile's library, by its formula written with its charge,
#: the first profile naming it winning: what a claim names where no row of
#: the claim is left to read it off.
LIBRARY_IONS: dict[str, ReagentCluster] = {}


for _library in REAGENT_CLUSTERS.values():
    for _cluster in _library:
        LIBRARY_IONS.setdefault(_signed(_cluster.formula, _cluster.charge), _cluster)


del _library, _cluster


def _order(value: Any) -> Any:
    """A value's place in a tie-break: a tuple's parts in order, a None among
    them before any text (an imported row may name no mechanism)."""
    if isinstance(value, tuple):
        return tuple((part is not None, str(part or "")) for part in value)
    return (True, str(value))


def _mode(values: Iterable[Any]) -> Any:
    """The value most often given, the first in :func:`_order` on a tie."""
    counts = Counter(value for value in values if value is not None)
    if not counts:
        return None
    best = max(counts.values())
    return min((value for value, n in counts.items() if n == best), key=_order)


def library_species(row: Row, claims: dict[str, dict]) -> Optional[Species]:
    """The library ion a batch peak is, where a sample's pre-pass claimed it.

    The ion is the one most of its claims name. What the claim recorded - its
    label, family, kind, works and exact mass - is read off the sample rows the
    claims made; where no such row is left (a sample folded without a run, or
    its run pruned), off the profiles' libraries by the ion. A fragment is no
    species: it is claimed only where its parent is committed in the same file.

    :param claims: Peak assignment id -> the ``provenance.reagent`` record of
        the sample row a member links, for the members a pre-pass claimed.
    :return: The ion, or None where no member is a pre-pass's claim, or the
        claims are a fragment's.
    """
    claimed = [
        member
        for member in row.members.values()
        if member.source_claim and member.ion_formula
    ]
    if not claimed:
        return None
    ion = _mode(member.ion_formula for member in claimed)
    if ion in FRAGMENT_IONS:
        return None
    records = [
        claims[member.peak_assignment_id]
        for member in claimed
        if member.ion_formula == ion and member.peak_assignment_id in claims
    ]
    if any(record.get("family") == FAMILY_FRAGMENT for record in records):
        return None
    if records:
        label = _mode(record.get("ion") for record in records)
        record = next(r for r in records if r.get("ion") == label)
        ladder = record.get("ladder") if isinstance(record.get("ladder"), dict) else {}
        grew_from = ladder.get("grew_from")
        mz = record.get("mz")
        return Species(
            kind=KIND_LIBRARY,
            ion_formula=ion,
            label=label,
            family=record.get("family"),
            ion_kind=record.get("kind"),
            references=tuple(record.get("references") or ()),
            observed=record.get("observed") or None,
            exact_mz=float(mz) if isinstance(mz, (int, float)) else None,
            grew_from=grew_from.get("ion") if isinstance(grew_from, dict) else None,
        )
    cluster = LIBRARY_IONS.get(ion)
    composition = ion.rstrip("+-")
    signs = ion[len(composition) :]
    return Species(
        kind=KIND_LIBRARY,
        ion_formula=ion,
        label=cluster.label if cluster else ion,
        family=cluster.family if cluster else None,
        ion_kind=cluster.kind if cluster else None,
        references=tuple(cluster.references) if cluster else (),
        observed=(cluster.observed or None) if cluster else None,
        exact_mz=(
            cluster.mz
            if cluster
            else ion_mz(composition, signs.count("+") - signs.count("-"))
        ),
    )


def listed_species(row: Row) -> Optional[Species]:
    """The listed compound a batch peak is, where its registry holds a formula
    a list tags as background.

    The species is the formula most of its files' own readings commit, read
    through the ion and mechanism most of them name; with none committing it,
    the formula most of its members name.
    """
    registry = [
        entry for entry in (row.anchor.candidates or []) if isinstance(entry, dict)
    ]
    listed = {
        entry.get("formula")
        for entry in registry
        if entry.get("formula")
        and BACKGROUND_TAG in ((entry.get("listing") or {}).get("tags") or [])
    }
    if not listed:
        return None
    members = [
        m for m in row.members.values() if m.formula in listed and m.role == ROLE_M0
    ]
    if not members:
        return None
    held = [m for m in members if m.tier in _COMMITTED] or members
    formula = _mode(m.formula for m in held)
    held = [m for m in held if m.formula == formula]
    reading = _mode((m.ion_formula, m.ionization_mechanism_id) for m in held)
    listing = next(
        (
            entry.get("listing")
            for entry in registry
            if entry.get("formula") == formula
            and isinstance(entry.get("listing"), dict)
        ),
        None,
    )
    return Species(
        kind=KIND_LISTED,
        ion_formula=reading[0],
        formula=formula,
        ionization_mechanism_id=reading[1],
        listing=listing,
    )


def species_of(row: Row, claims: dict[str, dict]) -> Optional[Species]:
    """The known species a batch peak is, a library ion before a listed
    compound; None for any other batch peak."""
    if is_isotope_line(row.anchor):
        return None
    return library_species(row, claims) or listed_species(row)


def sample_decision(
    member: Member, species: Species, lines: Sequence[Optional[str]] = ()
) -> Optional[str]:
    """What becomes of a present species' member in one file: None where the
    claim rewrites it, :data:`ALREADY` where it already reads the species,
    else why it is kept.

    :param lines: The isotope labels of the members of the file that name the
        batch peak as the owner of their line (None for one no row labels). A
        listed compound's claim keeps a member with lines, which are another
        formula's, unless it reads the compound's own formula
        (:meth:`Species.lifts`). A library ion's claim takes the lines with
        the ion, so it keeps a member with a line the ion cannot have
        (:meth:`Species.can_have`): a 13C line under a carbon-free ion.
    """
    if species.reads(member):
        return ALREADY
    if species.kind == KIND_LISTED:
        lifts = species.lifts(member)
        return claim_keeps(member_reading(member, lines), owns_line=lambda _: lifts)
    return claim_keeps(member_reading(member, lines), owns_line=species.can_have)


def _claimed_member(member: Member, species: Species) -> dict:
    """A member as the claim leaves it, as the consensus votes on it."""
    if species.lifts(member):
        return {**_as_voted(member), "tier": LISTED_CLAIM_TIER}
    reading = species.reading()
    return {
        "assigned_formula": reading["formula"],
        "ion_formula": reading["ion_formula"],
        "ionization_mechanism_id": reading["ionization_mechanism_id"],
        "tier": TIER_UNASSIGNED if species.kind == KIND_LIBRARY else LISTED_CLAIM_TIER,
        "fit_score": None,
        "intensity": member.intensity,
        "role": ROLE_REAGENT if species.kind == KIND_LIBRARY else ROLE_M0,
        "owner_batch_peak_id": None,
    }


def _as_voted(member: Member) -> dict:
    return {
        "assigned_formula": member.formula,
        "ion_formula": member.ion_formula,
        "ionization_mechanism_id": member.ionization_mechanism_id,
        "tier": member.tier,
        "fit_score": member.fit_score,
        "intensity": member.intensity,
        "role": member.role,
        "owner_batch_peak_id": member.owner_batch_peak_id,
    }


def claim_turns(row: Row, species: Species, samples: dict[str, Optional[str]]) -> bool:
    """Whether the claim makes the species the batch peak's reading: the
    consensus over its members as the claim would leave them reads the
    species' role, formula and ion.

    A claimed member carries no fit, so it votes at the floor weight the
    consensus gives a member without one, but for a member the claim only
    lifts, which keeps its own; every other member votes as it stands.
    """
    members = [
        _claimed_member(member, species)
        if samples.get(sample) is None
        else _as_voted(member)
        for sample, member in row.members.items()
    ]
    consensus = vote_consensus(members, batch_peak_id=row.batch_peak_id)
    expected = species.reading()
    if species.kind == KIND_LIBRARY:
        return (
            consensus.consensus_role == ROLE_REAGENT
            and consensus.consensus_ion_formula == expected["ion_formula"]
        )
    return (
        not consensus.consensus_role
        and consensus.consensus_formula == expected["formula"]
    )


def earlier_own(anchor: Any, species: Species) -> Optional[set[str]]:
    """The samples the anchor's earlier decision of this species read as
    their file's own (:meth:`Species.own_test`); None where the anchor
    carries no record of the species."""
    record = known_species_record_of(anchor)
    earlier = (record or {}).get("species")
    if not isinstance(earlier, dict) or (
        earlier.get("kind"),
        earlier.get("ion_formula"),
        earlier.get("formula"),
    ) != (species.kind, species.ion_formula, species.formula):
        return None
    return set(record.get("own_test_samples") or ())


def ladder_claimed(anchor: Any, species: Species) -> frozenset[str]:
    """The samples the batch's water ladder claimed a species in at the
    anchor: those whose member its measurement, or one before it, rewrote as
    the rung (``batch_water_ladder.claimed_samples``). A rung passes per
    acquisition segment, so its claim is the batch's word, never a file's
    own test, whatever row the sample links. Empty where the anchor carries
    no measurement of the species' ion."""
    record = water_ladder_record_of(anchor)
    if record is None or record["rung"].get("ion_formula") != species.ion_formula:
        return frozenset()
    return frozenset(record.get("claimed_samples") or ())


def own_tests(row: Row, species: Species) -> list[str]:
    """The samples whose file's own test held, as the decision pools them."""
    earlier = earlier_own(row.anchor, species)
    claimed = ladder_claimed(row.anchor, species)
    return sorted(
        sample
        for sample, member in row.members.items()
        if species.own_test(member, earlier, claimed)
    )


def _evidence(
    row: Row, own: list[str], files: int, samples: dict[str, Optional[str]]
) -> PooledEvidence:
    return PooledEvidence(
        files=files,
        present=len(row.members),
        test_held=len(own),
        claimable=sum(1 for decision in samples.values() if decision is None),
        kept=sum(1 for decision in samples.values() if decision not in (None, ALREADY)),
    )


def species_key(species: Species) -> tuple[str, Optional[str], Optional[str]]:
    """What makes two batch peaks' species one: its kind, ion and formula."""
    return (species.kind, species.ion_formula, species.formula)


def reads_on_twin(member: Optional[Member], species: Species) -> bool:
    """Whether a twin's member reads the species in its sample: claimed as
    the ion, or the listed formula at any tier."""
    return member is not None and (species.reads(member) or species.lifts(member))


def decide_row(
    row: Row,
    species: Species,
    files: int,
    carrying: Carrying,
    twins: Sequence[Row] = (),
) -> Decision:
    """Decide one species once for its partition, and what its claim does in
    each file.

    :param files: The partition's files.
    :param carrying: (sample, batch peak) -> the isotope labels of the members
        of the sample that name the batch peak as the owner of their line.
    :param twins: The other batch peaks of the species' trace, where this one
        claims it (:func:`settle_twins`): a sample that reads the species on
        one of them is kept, so the claim writes no second copy of it there.
    """
    samples = {
        sample: sample_decision(
            member, species, carrying.get((sample, row.batch_peak_id), ())
        )
        for sample, member in sorted(row.members.items())
    }
    for sample, decided in samples.items():
        if decided is None and any(
            reads_on_twin(twin.members.get(sample), species) for twin in twins
        ):
            samples[sample] = KEPT_ON_TWIN
    own = own_tests(row, species)
    verdict = decide_known_species(_evidence(row, own, files, samples))
    decision = Decision(
        row, species, verdict, own=own, twins=[twin.batch_peak_id for twin in twins]
    )
    if not verdict.present:
        return decision
    decision.samples = samples
    if manual_pin_of(row.anchor) is not None:
        decision.held = HELD_CURATED
    elif any(d is None for d in samples.values()) and not claim_turns(
        row, species, samples
    ):
        decision.held = HELD_VOTE
    return decision


def settle_twins(
    decisions: list[Decision], files: int, carrying: Carrying
) -> list[Decision]:
    """Let one batch peak claim each species of a partition.

    Where the fold split a species' trace over two batch peaks, both may be
    decided present, and both would claim it in a sample they share: the
    second claim rewrites what that sample reads there as a second copy of
    the species, an analyte included. Each of the species' batch peaks
    decided present and free to claim is decided again with the others as
    its twins, in the most files first (the first by id on a tie, as
    ``batch_species_for`` picks for a next run), and the first that still
    claims claims it; each other one is held for it (:data:`HELD_TWIN`).
    Where none claims beside its twins, say one held on the vote once the
    samples that read the species on a twin keep their reading, each stands
    as decided with its twins, and none writes.

    :return: The decisions, the free ones of a split trace decided again.
    """
    by_key: dict[tuple, list[Decision]] = defaultdict(list)
    for decision in decisions:
        by_key[species_key(decision.species)].append(decision)
    settled = {id(decision): decision for decision in decisions}
    for group in by_key.values():
        free = [d for d in group if d.verdict.present and d.held is None]
        if len(group) < 2 or not free:
            continue
        again: dict[int, Decision] = {}
        claiming: Optional[Decision] = None
        for candidate in sorted(
            free, key=lambda d: (-len(d.row.members), d.row.batch_peak_id)
        ):
            again[id(candidate)] = decide_row(
                candidate.row,
                candidate.species,
                files,
                carrying,
                twins=[d.row for d in group if d is not candidate],
            )
            if again[id(candidate)].claims:
                claiming = candidate
                break
        if claiming is None:
            settled.update(again)
            continue
        settled[id(claiming)] = again[id(claiming)]
        claiming_mz = round(
            trace_centre(claiming.row.anchor.mz, claiming.row.members.values()), 6
        )
        for decision in free:
            if decision is not claiming:
                decision.held = HELD_TWIN
                decision.twin_of = claiming.row.batch_peak_id
                decision.twin_of_mz = claiming_mz
    return [settled[id(decision)] for decision in decisions]


def _core_of(decision: Decision, library: list[Decision]) -> Optional[Decision]:
    """The species a library ion's trace is read against: the ion its ladder
    grew from, else the partition's brightest reagent or calibrant ion, else
    its brightest library ion. None for the core itself."""
    by_label = {d.species.label: d for d in library}
    core = (
        by_label.get(decision.species.grew_from) if decision.species.grew_from else None
    )
    if core is None:
        primary = [
            d for d in library if d.species.family in (FAMILY_REAGENT, FAMILY_CALIBRANT)
        ] or library
        core = max(
            primary,
            key=lambda d: (d.row.anchor.max_intensity or 0.0, d.row.batch_peak_id),
            default=None,
        )
    if core is None or core.row.batch_peak_id == decision.row.batch_peak_id:
        return None
    return core


def read_co_variations(rows: list[Row], decisions: list[Decision]) -> None:
    """Read each species' trace against its core's, and record it on the
    decision: a library ion against the ion its ladder grew from or the
    source's primary ion, a listed compound as the co-variation reading left
    it against its own other channel. Display-only (decision 35).

    The pair is read by the co-variation reading's own function
    (``coherence.read_pair``), with its one normalisation: log10, divided by
    the reagent signal of every reagent ion of the partition but the two read,
    the batch's common mode removed, read off every monoisotopic, unclaimed
    batch peak of the partition and the species' own (MAS-983).
    """
    library = [d for d in decisions if d.species.kind == KIND_LIBRARY]
    for decision in decisions:
        if decision.species.kind == KIND_LISTED:
            record = standing_co_variation_record(decision.row.anchor)
            if record is not None:
                decision.co_variation = {
                    "core": "channel",
                    "partner_batch_peak_id": record.get("partner_batch_peak_id"),
                    "partner_channel": record.get("partner_channel"),
                    "verdict": record.get("verdict"),
                    "r": record.get("r"),
                    "n_spectra": record.get("n_spectra"),
                    "reason": record.get("reason"),
                }
    pairs = [(d, _core_of(d, library)) for d in library]
    pairs = [(d, core) for d, core in pairs if core is not None]
    if not pairs:
        return
    keys = {
        row.batch_peak_id
        for row in rows
        if not is_isotope_line(row.anchor) and not row.anchor.consensus_role
    }
    keys |= {d.row.batch_peak_id for d, _ in pairs}
    keys |= {core.row.batch_peak_id for _, core in pairs}
    by_id = {row.batch_peak_id: row for row in rows}

    def trace(key: str) -> dict[str, float]:
        return {
            sample: member.intensity
            for sample, member in by_id[key].members.items()
            if member.intensity
        }

    traces = {key: trace(key) for key in sorted(keys)}
    # The partition's reagent ions, as the co-variation reading's normaliser
    # reads them (``batch_coherence.partition_anchors``).
    reagents = {
        row.batch_peak_id: trace(row.batch_peak_id)
        for row in rows
        if not is_isotope_line(row.anchor) and row.anchor.consensus_role == ROLE_REAGENT
    }
    for decision, core in pairs:
        reading = read_pair(
            traces,
            decision.row.batch_peak_id,
            core.row.batch_peak_id,
            reagent_traces=reagents,
        )
        decision.co_variation = {
            "core": "ion",
            "core_batch_peak_id": core.row.batch_peak_id,
            "core_ion": core.species.label,
            **reading.to_json(),
        }


def plan_partition(
    rows: list[Row], claims: dict[str, dict], counts: dict
) -> list[Decision]:
    """One partition's species, decided. ``counts`` is filled in."""
    files = len({sample for row in rows for sample in row.members})
    counts["files"] = files
    carrying = carrying_of(
        (member.sample_item_id, member.owner_batch_peak_id, member.isotope_label)
        for row in rows
        for member in row.members.values()
    )
    decisions = []
    for row in sorted(rows, key=lambda r: r.batch_peak_id):
        species = species_of(row, claims)
        if species is not None:
            decisions.append(decide_row(row, species, files, carrying))
    decisions = settle_twins(decisions, files, carrying)
    for decision in decisions:
        species = decision.species
        counts["species"] += 1
        counts[species.kind] += 1
        counts[decision.verdict.verdict] += 1
        if decision.held is not None:
            counts["held"] += 1
        elif decision.claims:
            counts["claimed"] += 1
    read_co_variations(rows, decisions)
    return decisions


def plan_batch(
    anchors: Iterable[Any],
    members: dict[str, dict[str, Member]],
    claims: dict[str, dict],
) -> Plan:
    """Every known species of the batch, decided once per partition.

    :param anchors: The batch's anchors.
    :param members: Anchor id -> sample -> its member.
    :param claims: Peak assignment id -> the ``provenance.reagent`` record of
        each row a pre-pass claimed (:func:`library_species`).
    :return: The decisions, and the counts.
    """
    by_partition: dict[Partition, list[Row]] = defaultdict(list)
    for anchor in sorted(anchors, key=lambda a: a.batch_peak_id):
        by_partition[partition_of(anchor)].append(
            Row(anchor, members.get(anchor.batch_peak_id, {}))
        )
    plan = Plan()
    for partition in sorted(by_partition, key=lambda p: (str(p[0]), str(p[1]))):
        counts = _empty_counts()
        plan.decisions.extend(plan_partition(by_partition[partition], claims, counts))
        plan.counts[partition] = counts
    return plan


# --- the records ----------------------------------------------------------------


def _member_reading(member: Member, reason: str) -> dict:
    return {
        "sample_item_id": member.sample_item_id,
        "reason": reason,
        "role": member.role,
        "formula": member.formula,
        "ion_formula": member.ion_formula,
        "tier": member.tier,
    }


def files_recorded(decision: Decision) -> tuple[list[dict], dict[str, int]]:
    """The files a record lists with their readings, and their counts by why:
    for a present species the files it kept, for one that is not the files
    that read it against the verdict - on their own test, or on an earlier
    decision's word."""
    row = decision.row
    if decision.verdict.present:
        entries = [
            _member_reading(row.members[sample], reason)
            for sample, reason in sorted(decision.samples.items())
            if reason not in (None, ALREADY)
        ]
    else:
        own = set(decision.own)
        entries = [
            _member_reading(member, OWN_CLAIM if sample in own else BATCH_CLAIM)
            for sample, member in sorted(row.members.items())
            if decision.species.reads(member)
        ]
    counts = dict(sorted(Counter(entry["reason"] for entry in entries).items()))
    return entries[:MAX_RECORDED_FILES], counts


def species_record(
    decision: Decision,
    *,
    reads: dict,
    batch_peak_run_id: Optional[str],
    displaced_members: Optional[dict[str, dict]] = None,
    rows_rewritten: int = 0,
    lines_rewritten: int = 0,
    rows_kept: Optional[dict[str, int]] = None,
) -> dict:
    """The record a batch peak carries of the decision."""
    files, by_reason = files_recorded(decision)
    displaced_members = displaced_members or {}
    return {
        "species": decision.species.to_json(),
        **decision.verdict.to_json(),
        "held": decision.held,
        "twin_of": decision.twin_of,
        "twin_of_mz": decision.twin_of_mz,
        "claimed": bool(displaced_members),
        "members_rewritten": len(displaced_members),
        "rows_rewritten": rows_rewritten,
        "lines_rewritten": lines_rewritten,
        "rows_kept": dict(sorted((rows_kept or {}).items())),
        "files_by_reason": by_reason,
        "files_recorded": files,
        "own_test_samples": list(decision.own),
        "co_variation": decision.co_variation,
        "displaced_members": displaced_members,
        "reads": reads,
        "batch_peak_run_id": batch_peak_run_id,
    }


def row_record(decision: Decision, batch_peak_run_id: Optional[str]) -> dict:
    """What a sample's row the claim rewrote records of the batch's decision."""
    verdict = decision.verdict.to_json()
    return {
        "batch_peak_id": decision.row.batch_peak_id,
        "verdict": verdict["verdict"],
        "files": verdict["files"],
        "present": verdict["present"],
        "test_held": verdict["test_held"],
        "batch_peak_run_id": batch_peak_run_id,
    }


# --- the run --------------------------------------------------------------------


@dataclass
class Marks:
    """Per member, what its sample's row says the decision must respect.

    :ivar hand: The (batch peak, sample) pairs whose row is a hand assignment.
    :ivar target: Those whose row was matched to a target compound.
    :ivar claims: Peak assignment id -> the ``provenance.reagent`` record of
        every row a pre-pass claimed.
    :ivar rows: (batch peak, sample) -> what the linked row reads, (role,
        formula, ion, tier), its isotope label, and whether it was written on
        the batch's word.
    """

    hand: set[tuple[str, str]] = field(default_factory=set)
    claimed: set[tuple[str, str]] = field(default_factory=set)
    target: set[tuple[str, str]] = field(default_factory=set)
    claims: dict[str, dict] = field(default_factory=dict)
    rows: dict[tuple[str, str], tuple[tuple, Optional[str], bool]] = field(
        default_factory=dict
    )


def _member_from(
    row: Any, anchor_mz: float, registry: Optional[list], marks: Marks
) -> Member:
    identity = resolve_candidate(registry, row.candidate)
    key = (row.batch_peak_id, row.sample_item_id)
    reading, label, batch = marks.rows.get(key, (None, None, False))
    return Member(
        sample_item_id=row.sample_item_id,
        sample_peak_id=str(row.sample_peak_id),
        intensity=row.intensity,
        mz=mz_from_delta(anchor_mz, row.mz_delta_ppm),
        role=role_name(row.role),
        owner_batch_peak_id=row.owner_batch_peak_id,
        formula=identity.get("formula"),
        ion_formula=identity.get("ion_formula"),
        ionization_mechanism_id=identity.get("ionization_mechanism_id"),
        tier=tier_name(row.tier),
        fit_score=row.fit_score,
        peak_assignment_id=row.peak_assignment_id,
        hand=key in marks.hand,
        claimed_line=key in marks.claimed,
        target=key in marks.target,
        isotope_label=label,
        row_reading=reading,
        row_batch=batch,
        batch_stage=(batch_mark_of(row) or {}).get("stage"),
    )


#: The reasons a pre-pass row names where the batch, not the file, claimed it.
_BATCH_REASONS = (REASON_BATCH_KNOWN_SPECIES, REASON_BATCH_WATER_LADDER)


async def _row_marks(
    session, sample_batch_id: str, batch_peak_ids: Optional[list[str]] = None
) -> Marks:
    """Per member, what its sample's row says the decision must respect
    (:class:`Marks`). A row was written on the batch's word where it names the
    decision - a library ion's under ``provenance.reagent.reason``, a listed
    compound's under its own key - or the batch's water ladder, whose claim
    on a rung is a segment's and not the file's own test."""
    query = (
        select(
            BatchPeakOccurrence.batch_peak_id,
            BatchPeakOccurrence.sample_item_id,
            PeakAssignment.peak_assignment_id,
            PeakAssignment.source,
            PeakAssignment.target_compound_id,
            PeakAssignment.role,
            PeakAssignment.assigned_formula,
            PeakAssignment.ion_formula,
            PeakAssignment.tier,
            PeakAssignment.isotope_label,
            PeakAssignment.provenance[("reagent", "reason")]
            .as_string()
            .label("reagent_reason"),
            PeakAssignment.provenance[REASON_BATCH_KNOWN_SPECIES]
            .as_string()
            .label("batch_listed"),
            PeakAssignment.provenance[("manual", "action")]
            .as_string()
            .label("manual_action"),
        )
        .join(
            PeakAssignment,
            PeakAssignment.peak_assignment_id == BatchPeakOccurrence.peak_assignment_id,
        )
        .join(BatchPeak, BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id)
        .where(BatchPeak.sample_batch_id == sample_batch_id)
    )
    if batch_peak_ids is not None:
        query = query.where(BatchPeakOccurrence.batch_peak_id.in_(batch_peak_ids))
    marks = Marks()
    reagent_rows: list[str] = []
    for row in (await session.execute(query)).all():
        key = (row.batch_peak_id, row.sample_item_id)
        # An isotope peak a hand M0 claimed is no decision on its peak, but is
        # kept as its M0's line off the live row: the ledger member may predate
        # the claim, as a hand edit folds nothing (MAS-1390).
        if decides_own_peak(row.source, {"manual": {"action": row.manual_action}}):
            marks.hand.add(key)
        elif row.source == SOURCE_MANUAL:
            marks.claimed.add(key)
        if row.target_compound_id:
            marks.target.add(key)
        if row.role == ROLE_REAGENT and row.source == SOURCE_REAGENT:
            reagent_rows.append(row.peak_assignment_id)
        marks.rows[key] = (
            (row.role, row.assigned_formula, row.ion_formula, row.tier),
            row.isotope_label,
            row.reagent_reason in _BATCH_REASONS or row.batch_listed is not None,
        )
    claims = marks.claims
    for start in range(0, len(reagent_rows), ROW_READ_CHUNK):
        for peak_assignment_id, provenance in (
            await session.execute(
                select(
                    PeakAssignment.peak_assignment_id, PeakAssignment.provenance
                ).where(
                    PeakAssignment.peak_assignment_id.in_(
                        reagent_rows[start : start + ROW_READ_CHUNK]
                    )
                )
            )
        ).all():
            record = (provenance or {}).get("reagent")
            if isinstance(record, dict):
                claims[peak_assignment_id] = record
    return marks


_MEMBER_COLUMNS = (
    BatchPeakOccurrence.batch_peak_id,
    BatchPeakOccurrence.sample_item_id,
    BatchPeakOccurrence.sample_peak_id,
    BatchPeakOccurrence.peak_assignment_id,
    BatchPeakOccurrence.intensity,
    BatchPeakOccurrence.mz_delta_ppm,
    BatchPeakOccurrence.role,
    BatchPeakOccurrence.owner_batch_peak_id,
    BatchPeakOccurrence.candidate,
    BatchPeakOccurrence.tier,
    BatchPeakOccurrence.fit_score,
    BatchPeakOccurrence.batch_written,
)


async def _load_batch(
    sample_batch_id: str,
) -> tuple[list[BatchPeak], dict[str, dict[str, Member]], dict[str, dict]]:
    """The batch's anchors, every anchor's members, and the claims' records."""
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
        rows = (
            await session.execute(
                select(*_MEMBER_COLUMNS)
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(BatchPeak.sample_batch_id == sample_batch_id)
            )
        ).all()
        marks = await _row_marks(session, sample_batch_id)
    by_id = {anchor.batch_peak_id: anchor for anchor in anchors}
    members: dict[str, dict[str, Member]] = defaultdict(dict)
    for row in rows:
        anchor = by_id[row.batch_peak_id]
        members[row.batch_peak_id][row.sample_item_id] = _member_from(
            row, anchor.mz, anchor.candidates, marks
        )
    return list(anchors), dict(members), marks.claims


#: The columns of a sample's row the rewrite reads.
_ROW_FIELDS = (
    "peak_assignment_id",
    "sample_peak_id",
    "sample_peak_mz",
    "sample_peak_intensity",
    "role",
    "assigned_formula",
    "ion_formula",
    "ionization_mechanism_id",
    "isotope_label",
    "isotope_formula",
    "source",
    "fit_score",
    "mz_error_ppm",
    "abundance_error",
    "tier",
    "target_compound_id",
    "target_ion_id",
    "owner_peak_assignment_id",
    "alternatives",
    "provenance",
)


def _as_dict(row: Any) -> dict:
    return {key: getattr(row, key) for key in _ROW_FIELDS}


async def _read_rows(session, ids: list[str]) -> dict[str, Any]:
    rows = {}
    for start in range(0, len(ids), ROW_READ_CHUNK):
        for row in (
            (
                await session.execute(
                    select(PeakAssignment).where(
                        PeakAssignment.peak_assignment_id.in_(
                            ids[start : start + ROW_READ_CHUNK]
                        )
                    )
                )
            )
            .scalars()
            .all()
        ):
            rows[row.peak_assignment_id] = row
    return rows


def _exemplar(decision: Decision, rows: dict[str, Any]) -> Optional[dict]:
    """A row of a file whose own reading committed a listed compound, the
    brightest such, for the reading a claim writes."""
    best = None
    for member in decision.row.members.values():
        row = rows.get(member.peak_assignment_id or "")
        if (
            row is None
            or not decision.species.reads(member)
            or row.mz_error_ppm is None
        ):
            continue
        if best is None or (row.sample_peak_intensity or 0.0) > (
            best.sample_peak_intensity or 0.0
        ):
            best = row
    return None if best is None else _as_dict(best)


@dataclass
class Written:
    """What one species' write did."""

    decision: Decision
    claimed: bool
    members_rewritten: int = 0
    rows_rewritten: int = 0
    lines_rewritten: int = 0
    rows_kept: dict[str, int] = field(default_factory=dict)


def restore_row(row: Any) -> bool:
    """Put back what a row read before the batch's claim rewrote it, where it
    still carries the claim and no person chose its reading since: a hand
    assignment replaces the row's reading and is left alone (MAS-874). A row
    a newer run wrote is another row, which no member of this decision links.
    A level of an older scale is kept apart
    (``identification_level.keep_older_scale_apart``).

    :return: Whether the row was put back.
    """
    provenance = row.provenance if isinstance(row.provenance, dict) else {}
    before = provenance.get(ROW_BEFORE_KEY)
    if not isinstance(before, dict) or row.source == SOURCE_MANUAL:
        return False
    for key, value in before.items():
        setattr(row, key, value)
    keep_older_scale_apart(row)
    return True


async def withdraw_species(
    session,
    sample_batch_id: str,
    members: dict[str, Any],
    lines: list[Any],
    rows: dict[str, Any],
    touched: set[str],
) -> dict[str, int]:
    """Withdraw an earlier decision's claims at one batch peak, now that this
    decision no longer reads the species present (MAS-874): every member the
    known-species stage marked, and its isotope lines, read again what they
    read before it, and so do the in-app rows it rewrote, but for those a
    person curated since. A member a newer fold or a person wrote carries no
    such mark and stays. A hand line the claim detached is linked under the
    M0 put back (``hand_lines.link_put_back``).

    :param members: Sample -> the anchor's member row.
    :param lines: The member rows of the anchor's isotope lines.
    :param rows: Peak assignment id -> the rows the members link.
    :param touched: The batch peaks whose consensus moves, added to where
        anything was put back.
    :return: How many members, rows and hand lines were put back, and the
        samples.
    """
    restored_members = restored_rows = 0
    samples: set[str] = set()
    put_back: list[tuple[str, Any]] = []
    for member in [*members.values(), *lines]:
        if not restore_marked(member, MARK_KNOWN_SPECIES):
            continue
        restored_members += 1
        samples.add(member.sample_item_id)
        row = rows.get(member.peak_assignment_id or "")
        if row is not None and restore_row(row):
            restored_rows += 1
            put_back.append((member.batch_peak_id, row))
    linked = await link_put_back(session, sample_batch_id, put_back)
    if restored_members:
        touched |= {member.batch_peak_id for member in [*members.values(), *lines]}
    touched |= {member.batch_peak_id for member in linked}
    return {
        "members_restored": restored_members,
        "rows_restored": restored_rows,
        "hand_lines_linked": len(linked),
        "samples": sorted(samples),
    }


def _claimed_row(
    own_row: Any,
    species: Species,
    batch_species: Optional[BatchSpecies],
    exemplar: Optional[dict],
    record: dict,
    level_of: Callable[[dict], dict],
) -> dict:
    """The values that claim a sample's row for the species: a library ion's
    (``reagent_pass.batch_species_row``), or a listed compound's, levelled
    with the facts its run recorded (``known_species.listed_species_row``)."""
    row = _as_dict(own_row)
    if batch_species is not None:
        return batch_species_row(row, batch_species, exact_mz=species.exact_mz)
    return listed_species_row(row, exemplar, species, record, level_of)


async def _write_species(
    decision: Decision,
    anchor: Any,
    members: dict[str, Any],
    lines: dict[str, list[tuple[Any, Any]]],
    rows: dict[str, Any],
    in_app_runs: Mapping[str, Callable[[dict], dict]],
    batch_peak_run_id: Optional[str],
    fresh_members: dict[str, Member],
) -> tuple[Written, dict[str, dict]]:
    """Claim one species in its files, on the ledger as it stands.

    :param members: Sample -> the anchor's member row.
    :param lines: Sample -> the (member row, anchor) of each isotope line the
        sample's member owns, for a library ion.
    :param in_app_runs: The runs this server computed, and what levels a row
        written into each (``relevel.in_app_levels``).
    :param fresh_members: Sample -> the member as the decision read it.
    :return: What was written, and each rewritten member's earlier state.
    """
    species = decision.species
    record = row_record(decision, batch_peak_run_id)
    registry = list(anchor.candidates or [])
    exemplar = (
        (_exemplar(decision, rows) or _registry_exemplar(anchor, species))
        if species.kind == KIND_LISTED
        else None
    )
    batch_species = (
        species.as_batch_species(record) if species.kind == KIND_LIBRARY else None
    )
    displaced: dict[str, dict] = {}
    rows_kept: Counter = Counter()
    rows_rewritten = lines_rewritten = 0
    for sample in sorted(decision.samples):
        if decision.samples[sample] is not None:
            continue
        member = members[sample]
        own_row = rows.get(member.peak_assignment_id or "")
        if own_row is None:
            rows_kept[ROW_KEPT_NO_ROW] += 1
        elif own_row.peak_assignment_run_id not in in_app_runs:
            rows_kept[ROW_KEPT_IMPORTED] += 1
        else:
            level_of = in_app_runs[own_row.peak_assignment_run_id]
            values = _claimed_row(
                own_row, species, batch_species, exemplar, record, level_of
            )
            for key, value in with_row_before(own_row, values).items():
                setattr(own_row, key, value)
            rows_rewritten += 1
        displaced[sample] = member_state(member)
        mark_member(member, MARK_KNOWN_SPECIES)
        if species.lifts(fresh_members[sample]):
            # Its own reading of the compound, lifted: what it measured stays.
            member.tier = tier_code(LISTED_CLAIM_TIER)
            continue
        if species.kind == KIND_LIBRARY:
            member.candidate = candidate_index(
                registry, None, species.ion_formula, None, source=SOURCE_REAGENT
            )
            member.role = role_code(ROLE_REAGENT)
            member.tier = tier_code(TIER_UNASSIGNED)
        else:
            member.candidate = candidate_index(
                registry,
                species.formula,
                species.ion_formula,
                species.ionization_mechanism_id,
                source=exemplar.get("source"),
            )
            member.role = role_code(ROLE_M0)
            member.tier = tier_code(LISTED_CLAIM_TIER)
        member.fit_score = None
        member.p_correct = None
        member.owner_batch_peak_id = None
        # A library ion's isotope lines go with it, as the pre-pass claims them.
        rewritten, kept = claim_lines(
            lines.get(sample, ()),
            own_row,
            rows,
            in_app_runs,
            stage=MARK_KNOWN_SPECIES,
            ion_formula=species.ion_formula,
            row_values=lambda line_row: batch_species_row(
                _as_dict(line_row), batch_species, exact_mz=species.exact_mz
            ),
        )
        lines_rewritten += rewritten
        rows_kept[ROW_KEPT_HAND_LINE] += kept
    if registry != (anchor.candidates or []):
        anchor.candidates = registry
    return (
        Written(
            decision,
            True,
            members_rewritten=len(displaced),
            rows_rewritten=rows_rewritten,
            lines_rewritten=lines_rewritten,
            rows_kept=dict(+rows_kept),
        ),
        displaced,
    )


async def _read_lines(
    session, ids: list[str], anchors: dict[str, Any]
) -> tuple[list[Any], dict[str, Any]]:
    """The isotope lines each member of these batch peaks owns, in its own
    sample, and their anchors added to ``anchors``: those that read as lines
    and those a stage marked, whatever they read now, as a library ion's
    claim leaves its lines reagent members (``claim_lines``). A claim takes
    only the first; a withdrawal is handed both, and ``restore_marked`` puts
    back only what this stage marked (MAS-1579).
    """
    line_members = (
        (
            await session.execute(
                select(BatchPeakOccurrence).where(
                    BatchPeakOccurrence.owner_batch_peak_id.in_(ids),
                    or_(
                        BatchPeakOccurrence.role == role_code(ROLE_ISO_CHILD),
                        BatchPeakOccurrence.batch_written.is_not(None),
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    line_anchors = dict(anchors)
    line_anchor_ids = sorted({m.batch_peak_id for m in line_members} - set(anchors))
    if line_anchor_ids:
        for anchor in (
            (
                await session.execute(
                    select(BatchPeak).where(
                        BatchPeak.batch_peak_id.in_(line_anchor_ids)
                    )
                )
            )
            .scalars()
            .all()
        ):
            line_anchors[anchor.batch_peak_id] = anchor
    return list(line_members), line_anchors


async def _write_chunk(
    sample_batch_id: str,
    decisions: list[Decision],
    files: dict[Partition, int],
    batch_peak_run_id: Optional[str],
) -> list[Written]:
    """Write a chunk of species in one transaction under the fold lock: claim
    those decided present in their files, read again as the ledger stands,
    record every one, and recompute the consensus of each batch peak the
    claims touched. A claiming species' twins' members are read with it, so
    a sample that reads it on one of them is kept (:func:`settle_twins`);
    what their rows mark is not needed for that."""
    ids = sorted({d.row.batch_peak_id for d in decisions})
    read_ids = sorted(set(ids) | {twin for d in decisions for twin in d.twins})
    async with async_session() as session:
        await _acquire_batch_fold_lock(session, sample_batch_id)
        anchors = {
            anchor.batch_peak_id: anchor
            for anchor in (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.batch_peak_id.in_(read_ids))
                )
            )
            .scalars()
            .all()
        }
        members: dict[str, dict[str, Any]] = defaultdict(dict)
        for member in (
            (
                await session.execute(
                    select(BatchPeakOccurrence).where(
                        BatchPeakOccurrence.batch_peak_id.in_(read_ids)
                    )
                )
            )
            .scalars()
            .all()
        ):
            members[member.batch_peak_id][member.sample_item_id] = member
        line_members, line_anchors = await _read_lines(session, ids, anchors)
        # Every member naming one of these as its owner, with the label its
        # sample's row gives the line.
        carrying = carrying_of(
            (
                await session.execute(
                    select(
                        BatchPeakOccurrence.sample_item_id,
                        BatchPeakOccurrence.owner_batch_peak_id,
                        PeakAssignment.isotope_label,
                    )
                    .outerjoin(
                        PeakAssignment,
                        PeakAssignment.peak_assignment_id
                        == BatchPeakOccurrence.peak_assignment_id,
                    )
                    .where(BatchPeakOccurrence.owner_batch_peak_id.in_(ids))
                )
            ).all()
        )
        marks = await _row_marks(session, sample_batch_id, ids)
        links = [
            m.peak_assignment_id
            for by_sample in members.values()
            for m in by_sample.values()
            if m.peak_assignment_id
        ] + [m.peak_assignment_id for m in line_members if m.peak_assignment_id]
        rows = await _read_rows(session, sorted(set(links)))
        run_ids = sorted({row.peak_assignment_run_id for row in rows.values()})
        in_app_runs = await in_app_levels(session, run_ids)

        def fresh_row(anchor: Any) -> Row:
            return Row(
                anchor,
                {
                    sample: _member_from(member, anchor.mz, anchor.candidates, marks)
                    for sample, member in members.get(anchor.batch_peak_id, {}).items()
                },
            )

        written: list[Written] = []
        displaced_of: dict[str, dict[str, dict]] = {}
        touched: set[str] = set()
        # Anchor id -> what a withdrawn decision put back there.
        restored: dict[str, dict] = {}
        for planned in decisions:
            anchor = anchors.get(planned.row.batch_peak_id)
            if anchor is None:
                continue
            fresh = fresh_row(anchor)
            species = (
                species_of(fresh, {}) if planned.species.kind == KIND_LISTED else None
            )
            if planned.species.kind == KIND_LISTED and (
                species is None or species.formula != planned.species.formula
            ):
                # The registry or the readings moved since: decided again next run.
                planned.held = HELD_MOVED if planned.verdict.present else None
                written.append(Written(planned, False))
                continue
            decision = decide_row(
                fresh,
                planned.species,
                files.get(partition_of(anchor), planned.verdict.evidence.files),
                carrying,
                twins=[fresh_row(anchors[t]) for t in planned.twins if t in anchors],
            )
            decision.co_variation = planned.co_variation
            if planned.held == HELD_TWIN and decision.verdict.present:
                decision.held = HELD_TWIN
                decision.twin_of = planned.twin_of
                decision.twin_of_mz = planned.twin_of_mz
            if decision.claims:
                by_sample: dict[str, list[tuple[Any, Any]]] = defaultdict(list)
                if decision.species.kind == KIND_LIBRARY:
                    for line in line_members:
                        # Still a line: a peak already claimed keeps its mark.
                        if line.owner_batch_peak_id == anchor.batch_peak_id and (
                            line.role == role_code(ROLE_ISO_CHILD)
                        ):
                            by_sample[line.sample_item_id].append(
                                (line, line_anchors[line.batch_peak_id])
                            )
                done, displaced = await _write_species(
                    decision,
                    anchor,
                    members[anchor.batch_peak_id],
                    by_sample,
                    rows,
                    in_app_runs,
                    batch_peak_run_id,
                    fresh.members,
                )
                if done.claimed:
                    touched.add(anchor.batch_peak_id)
                    touched |= {
                        line_anchor.batch_peak_id
                        for pairs in by_sample.values()
                        for _, line_anchor in pairs
                    }
                    displaced_of[anchor.batch_peak_id] = displaced
                written.append(done)
            else:
                if not decision.verdict.present:
                    withdrawn = await withdraw_species(
                        session,
                        sample_batch_id,
                        members.get(anchor.batch_peak_id, {}),
                        [
                            line
                            for line in line_members
                            if line.owner_batch_peak_id == anchor.batch_peak_id
                        ],
                        rows,
                        touched,
                    )
                    if withdrawn["members_restored"]:
                        restored[anchor.batch_peak_id] = withdrawn
                written.append(Written(decision, False))
        now = datetime.now(timezone.utc)
        if touched:
            await session.flush()
            await _recompute_consensus(session, touched, now)
        for done in written:
            anchor = anchors.get(done.decision.row.batch_peak_id)
            if anchor is None:
                continue
            provenance = dict(anchor.provenance or {})
            provenance[KNOWN_SPECIES_KEY] = species_record(
                done.decision,
                reads=reading_of(anchor),
                batch_peak_run_id=batch_peak_run_id,
                displaced_members=displaced_of.get(anchor.batch_peak_id),
                rows_rewritten=done.rows_rewritten,
                lines_rewritten=done.lines_rewritten,
                rows_kept=done.rows_kept,
            )
            if anchor.batch_peak_id in restored:
                # What the withdrawn decision's claims read again: the samples
                # are judged again from it (``batch_stages.judge_again``).
                provenance[KNOWN_SPECIES_KEY]["restored"] = restored[
                    anchor.batch_peak_id
                ]
            anchor.provenance = provenance
            anchor.batch_peak_utc_modified = now
        await _records_written(session, sample_batch_id)
        await session.commit()
    return written


async def _records_written(session, sample_batch_id: str) -> None:
    """After the stage wrote or cleared its records: mark the batch's shared
    readings again (``batch_shared_readings``), since a twin record makes or
    breaks a mark and a consensus recompute in the same write read the pairs
    before the records, then touch the ledger."""
    await mark_shared_readings(session, [sample_batch_id])
    await touch_ledger(session, sample_batch_id)


async def _clear_stale_records(sample_batch_id: str, kept: set[str]) -> int:
    """Take the record off every batch peak this decision did not read: a new
    decision replaces every record."""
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
        cleared = 0
        for anchor in anchors:
            # Its own records, those a recompute marked stale too.
            if (
                anchor.batch_peak_id in kept
                or known_species_record_of(anchor, stale=True) is None
            ):
                continue
            provenance = dict(anchor.provenance or {})
            provenance.pop(KNOWN_SPECIES_KEY, None)
            anchor.provenance = provenance
            cleared += 1
        if cleared:
            await _records_written(session, sample_batch_id)
        await session.commit()
    return cleared


def summarise(plan: Plan, written: list[Written], cleared: int = 0) -> dict:
    """The run's summary: the counts per partition and over the batch, and the
    species, each as the write decided it on the ledger as it stood then."""
    final = {done.decision.row.batch_peak_id: done for done in written}
    by_partition: dict[Partition, dict] = {}
    for partition, counts in plan.counts.items():
        by_partition[partition] = {**_empty_counts(), "files": counts.get("files", 0)}
    decisions = []
    for planned in plan.decisions:
        done = final.get(planned.row.batch_peak_id)
        decision = planned if done is None else done.decision
        decisions.append(decision)
        counts = by_partition[partition_of(planned.row.anchor)]
        counts["species"] += 1
        counts[decision.species.kind] += 1
        counts[decision.verdict.verdict] += 1
        if decision.held is not None:
            counts["held"] += 1
        elif done is not None and done.claimed:
            counts["claimed"] += 1
    claimed = [done for done in written if done.claimed]
    rows_kept: Counter = Counter()
    kept: Counter = Counter()
    for done in claimed:
        rows_kept.update(done.rows_kept)
    for decision in decisions:
        kept.update(
            reason
            for reason in decision.samples.values()
            if reason not in (None, ALREADY)
        )
    rows = [
        {"ionization_mode_id": mode_id, "instrument_type": instrument_type, **counts}
        for (mode_id, instrument_type), counts in sorted(
            by_partition.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))
        )
    ]
    held = Counter(d.held for d in decisions if d.held is not None)
    return {
        "thresholds": thresholds(),
        "partitions": rows,
        **{key: sum(row.get(key, 0) for row in rows) for key in _COUNTS},
        "held_by_reason": dict(sorted(held.items())),
        "members_rewritten": sum(done.members_rewritten for done in claimed),
        "rows_rewritten": sum(done.rows_rewritten for done in claimed),
        "lines_rewritten": sum(done.lines_rewritten for done in claimed),
        "rows_kept": dict(sorted(rows_kept.items())),
        "samples_kept": dict(sorted(kept.items())),
        "records_cleared": cleared,
        "species_listed": [d.to_json() for d in decisions[:MAX_LISTED]],
        "species_listed_at_most": MAX_LISTED,
    }


async def run_batch_known_species(
    sample_batch_id: str, batch_peak_run_id: Optional[str] = None
) -> dict:
    """Decide the batch's known species, claim the present ones, and record
    every one.

    :return: The run's summary (:func:`summarise`).
    """
    anchors, members, claims = await _load_batch(sample_batch_id)
    plan = await asyncio.to_thread(plan_batch, anchors, members, claims)
    files = {partition: counts["files"] for partition, counts in plan.counts.items()}
    written: list[Written] = []
    for start in range(0, len(plan.decisions), WRITE_CHUNK):
        written.extend(
            await _write_chunk(
                sample_batch_id,
                plan.decisions[start : start + WRITE_CHUNK],
                files,
                batch_peak_run_id,
            )
        )
    cleared = await _clear_stale_records(
        sample_batch_id, {d.row.batch_peak_id for d in plan.decisions}
    )
    return summarise(plan, written, cleared)


def deciding_outcome(summary: dict, sample_batch_id: str) -> dict:
    """The controller result the background-task decorator reports from."""
    notification_data = {"sample_batch_id": sample_batch_id}
    if not summary["species"]:
        return {
            "status": "partial",
            "message": (
                "No known species was read: no batch peak is a source ion a "
                "sample's pre-pass claimed, or a compound a list tags as "
                "background."
            ),
            "data": summary,
            "_notification_data": notification_data,
        }
    return {
        "status": "success",
        "message": (
            f"Decided {summary['species']} known species: {summary['present']} "
            f"present, {summary['absent']} absent and {summary['unpooled']} in too "
            f"few samples to pool; {summary['claimed']} claimed in "
            f"{summary['members_rewritten']} more sample"
            f"{'s' if summary['members_rewritten'] != 1 else ''}, "
            f"{summary['held']} held.{kept_by_claim(summary['rows_kept'])}"
        ),
        "data": summary,
        "_notification_data": notification_data,
    }


@api_controller_background_task(
    success_notification_rooms=["sample_batch_id"],
    success_reload=[("peak_assignment", "sample_batch_id")],
    error_notification_rooms=["sample_batch_id"],
)
async def decide_batch_known_species(
    sample_batch_id: str,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
    batch_peak_run_id: str | None = None,
) -> dict:
    """Decide the batch's known species, as a batch run: the pass's
    ``batch_peak_run_id`` where it runs in one, else a run of its own.
    Rewrites the members and the samples' in-app rows of each species
    claimed; emits ``peak_assignment_reload`` so the ledgers refresh."""
    config = thresholds()
    summary = await in_batch_run(
        sample_batch_id,
        ACTION_KNOWN_SPECIES,
        lambda run_id: run_batch_known_species(
            sample_batch_id, batch_peak_run_id=run_id
        ),
        batch_peak_run_id=batch_peak_run_id,
        config=config,
        user_id=user_id,
    )
    return {**deciding_outcome(summary, sample_batch_id), "config": config}


__all__ = [
    "BACKGROUND_TAG",
    "BATCH_CLAIM",
    "HELD_CURATED",
    "HELD_MOVED",
    "HELD_TWIN",
    "HELD_VOTE",
    "KEPT_HAND_ASSIGNED",
    "OWN_CLAIM",
    "Decision",
    "Marks",
    "Plan",
    "Row",
    "claim_turns",
    "decide_batch_known_species",
    "decide_row",
    "deciding_outcome",
    "earlier_own",
    "ladder_claimed",
    "listed_species",
    "library_species",
    "own_tests",
    "plan_batch",
    "run_batch_known_species",
    "sample_decision",
    "settle_twins",
    "species_of",
    "species_record",
    "summarise",
]
