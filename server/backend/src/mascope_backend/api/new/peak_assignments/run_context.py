"""The stage list's terms, and one sample's pass through it.

The stages and the judging round (:class:`Stage`, :data:`STAGES`,
:data:`ROUND`); what a path's propose stage proposes, where its measurement
model comes from and whose rules it judges under (:class:`Proposal`,
:class:`Measurement`, :class:`Rules`); the paths themselves
(:class:`AssignmentPath`, :data:`RUN`, :data:`DECOY`, :data:`INGEST_FOLD`,
:data:`BATCH_SEARCH`, :data:`PROPAGATION`, :data:`PERSONS_CHOICE`,
:data:`PATHS`); the batch's decisions as declared inputs of the list
(:class:`BatchInput`, :data:`BATCH_INPUTS`, :func:`claims_after_the_known_set`,
:func:`batch_kinds`); what the formula search proposed
(:class:`SearchProposal`); and the pass every stage reads and fills
(:class:`RunContext`).

Split from ``pipeline``, which re-exports its public names, so
``from ...pipeline import RunContext`` keeps working. The lowest of the
pipeline's six modules: it imports none of the others.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import pandas as pd

from mascope_backend.api.new.peak_assignments import (
    given_rivals,
    judging_loop,
    kept_measurement,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments.batch_decisions import (
    KIND_ISOTOPOLOGUE_STRIP,
    KIND_KNOWN_SPECIES,
    KIND_LISTED_COMPOUND,
    KIND_SERIES,
    KIND_WATER_RUNG,
    BatchDecisions,
    ListedDecision,
)
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.decoy import DecoyPlan
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.prepasses import SourceIonHits
from mascope_backend.api.new.peak_assignments.tiering import LineGate
from mascope_backend.socket.notifications import (
    UserNotification,
    send_progress_user_notification,
)
from mascope_tools.composition.measurement_model import MeasurementModel


class Stage(StrEnum):
    """A stage of the list, in the order every path runs them."""

    RESOLVE = "resolve"
    CLAIM = "claim"
    PROPOSE = "propose"
    SCORE = "score"
    ELECT = "elect"
    REFIT = "refit"
    JUDGE = "judge"
    CAP = "cap"
    LEVEL = "level"
    MS2 = "ms2"
    PERSIST = "persist"


#: The stages, in order.
STAGES: tuple[Stage, ...] = tuple(Stage)

#: The judging round: run in this order, and again from its first stage until
#: the reading changes reach a fixed point.
ROUND: tuple[Stage, ...] = (Stage.REFIT, Stage.JUDGE, Stage.CAP)


class Proposal(StrEnum):
    """What a path's propose stage proposes."""

    #: The known set (Stage A), then the formula search over the peaks it
    #: leaves and the ones its lists read, where the config asks for it.
    KNOWN_AND_SEARCH = "known set and search"
    #: The known set alone.
    KNOWN = "known set"
    #: The formula search over the representatives of the batch's unassigned
    #: anchors that the sample holds (``batch_untargeted``).
    SEARCH = "search on the representatives"
    #: One given formula per member: the reading the batch decided for each
    #: anchor the sample holds a member of, proposed to the member's peak as a
    #: list proposes its formula to a peak.
    GIVEN = "one given formula per member"
    #: The person's formula: a hand assignment's on a sample's row, a pin's on
    #: a batch peak's members.
    PERSONS_FORMULA = "the person's formula"


class Measurement(StrEnum):
    """Where a path's measurement model comes from: the centre and width a
    mass error is read against, and the tolerance a line's share is."""

    #: Fitted on the path's own readings at the model's two named points:
    #: Stage A's lines and its commits' envelopes (v1), and the mass gate's
    #: corroborated commits and source lines (v2).
    FITTED = "fitted"
    #: A decoy's control's, recorded on the control and never fitted again on
    #: the decoy's wrong readings (``decoy.DecoyPlan``).
    CONTROL = "control"
    #: The sample's own, as its latest run recorded it: the measurement model
    #: it scored and capped at, its centre, width and line-share tolerance
    #: (``model_readers.recorded_measurement``). A sample no run recorded one for
    #: scores at the instrument class's width and its reagent lines' centre,
    #: and its refit stage refits that on what the path committed and the
    #: source's own lines, as a run's does.
    RECORDED = "recorded"


class Rules(StrEnum):
    """What a path's judge and cap stages ask of its readings."""

    #: Every rule a run asks: the reading changes and every cap.
    RUN = "run"
    #: The rules about the spectrum alone, which a person's choice is asked:
    #: whether the lines its formula predicts are there (``tiering.ask_absent_line``,
    #: step 3.4e). The others weigh rivals, channels, lists and the context's
    #: windows, which a person's choice is not; a missing line is missing whoever
    #: named the formula. Whether the unresolved-peak rule is one of them is
    #: MAS-766's open call; until it is made, it is not.
    SPECTRUM = "spectrum"


@dataclass(frozen=True)
class AssignmentPath:
    """A configuration of the stage list.

    :param name: The path, as a log line or a test names it.
    :param start: The stage it starts at; it runs every stage after it.
    :param proposal: What its propose stage proposes.
    :param measurement: Where its measurement model comes from.
    :param rules: What its judge and cap stages ask.
    :param reads_ms2: Whether its MS2 stage reads the sample's MS2 over the
        ledger it judged (``ms2_pass``): a run's alone, which keeps a ledger
        of the sample's own.
    """

    name: str
    start: Stage
    proposal: Proposal
    measurement: Measurement
    rules: Rules = Rules.RUN
    reads_ms2: bool = False

    def stages(self) -> tuple[Stage, ...]:
        """The stages this path runs, in order, a round counted once."""
        return STAGES[STAGES.index(self.start) :]


#: A sample's run: the known set and the search, at the measurement it fits,
#: and its MS2 read over what it judged.
RUN = AssignmentPath(
    "run",
    Stage.RESOLVE,
    Proposal.KNOWN_AND_SEARCH,
    Measurement.FITTED,
    reads_ms2=True,
)

#: A decoy arm of a run (``decoy.py``): its control's measurement.
DECOY = AssignmentPath(
    "decoy", Stage.RESOLVE, Proposal.KNOWN_AND_SEARCH, Measurement.CONTROL
)

#: The run-less ingest fold: the known set alone, folded straight into the
#: batch ledger with no run written (``batch_fold.fold_sample_peaks_without_run``).
INGEST_FOLD = AssignmentPath(
    "ingest fold", Stage.RESOLVE, Proposal.KNOWN, Measurement.FITTED
)

#: The batch's untargeted search, one sample at a time: the search on the
#: representatives that sample holds, at its recorded measurement. Its rows are
#: merged across the batch's samples before any is written
#: (``batch_untargeted.run_batch_untargeted_search``).
BATCH_SEARCH = AssignmentPath(
    "batch search", Stage.RESOLVE, Proposal.SEARCH, Measurement.RECORDED
)

#: The batch's decisions measured on one sample's members: the batch search's
#: propagation of what it found, the series detection's proposals and an
#: import's readings (``batch_untargeted._propagate_to_sample``).
PROPAGATION = AssignmentPath(
    "propagation", Stage.RESOLVE, Proposal.GIVEN, Measurement.RECORDED
)

#: A person's choice: the hand assignment on a sample's row
#: (``curation.curate_assignment``) and the batch's *Use this*, a pin measured
#: on each member (``batch_curation``). Both read one rule set, the spectrum's,
#: at the gate the sample's run recorded; a pin in a sample no run asked lines
#: in, at the gate a run of it would ask at.
PERSONS_CHOICE = AssignmentPath(
    "person's choice",
    Stage.RESOLVE,
    Proposal.PERSONS_FORMULA,
    Measurement.RECORDED,
    Rules.SPECTRUM,
)

#: Every path, in the order this module names them.
PATHS: tuple[AssignmentPath, ...] = (
    RUN,
    DECOY,
    INGEST_FOLD,
    BATCH_SEARCH,
    PROPAGATION,
    PERSONS_CHOICE,
)


@dataclass(frozen=True)
class BatchInput:
    """A kind of batch decision a pass reads (``batch_decisions``).

    :param kind: The kind (``batch_decisions.KINDS``).
    :param stage: The stage it enters at: the one that decides what the
        decision decides.
    :param decoy: Whether a decoy arm reads it. A source ion and a listed
        compound are claimed by an arm as its control claims them; a strip and
        a series are the control's chemistry, and an arm's own lines decide.
    """

    kind: str
    stage: Stage
    decoy: bool


#: What a pass reads of its batch's decisions, the stage each enters at, and
#: what a decoy arm does with it.
BATCH_INPUTS: tuple[BatchInput, ...] = (
    # A library ion the batch decided present: claimed as the source's on the
    # known set's rows (:func:`claims_after_the_known_set`).
    BatchInput(KIND_KNOWN_SPECIES, Stage.ELECT, decoy=True),
    # A rung the water ladder passed in the sample's segment: claimed so too.
    BatchInput(KIND_WATER_RUNG, Stage.ELECT, decoy=True),
    # A listed compound decided present: proposed at candidate, citing it.
    BatchInput(KIND_LISTED_COMPOUND, Stage.PROPOSE, decoy=True),
    # A stripped row: read as the parent's line, which the judging reads.
    BatchInput(KIND_ISOTOPOLOGUE_STRIP, Stage.JUDGE, decoy=False),
    # A series: stamped on its reading, a second observation of it
    # (``tiering.series_anchor``).
    BatchInput(KIND_SERIES, Stage.JUDGE, decoy=False),
)


def claims_after_the_known_set(path: AssignmentPath) -> bool:
    """Whether a path claims its batch's source ions on the known set's rows
    (``batch_decisions.claim_source_ions``): the batch's own passes have none
    for the keep rules to ask, and claim them in the claim stage."""
    return path.proposal in (Proposal.KNOWN_AND_SEARCH, Proposal.KNOWN)


def batch_kinds(path: AssignmentPath, *, decoy: bool) -> frozenset[str]:
    """The kinds of batch decision a pass reads: each one whose stage the path
    runs as a run runs it, and on a decoy arm only those an arm reads.

    Every path claims the source's peaks. A listed compound is proposed only
    where the propose stage proposes the known set, which it stands beside;
    the inputs the judging reads, only where the judging asks a run's rules.
    """
    kinds = set()
    for one in BATCH_INPUTS:
        if decoy and not one.decoy:
            continue
        if one.stage is Stage.PROPOSE and path.proposal not in (
            Proposal.KNOWN_AND_SEARCH,
            Proposal.KNOWN,
        ):
            continue
        if one.stage is Stage.JUDGE and path.rules is not Rules.RUN:
            continue
        kinds.add(one.kind)
    return frozenset(kinds)


@dataclass
class SearchProposal:
    """What the formula search proposed, for the stages after it.

    :param remainder: The peaks it enumerated, by m/z.
    :param frame: The frame it scored over, positionally indexed.
    :param columns: The frame's columns it read.
    :param mechanism_id_by_notation: The searched channels.
    :param scope: What it was offered, for the run's record.
    :param excluded: The peaks earlier stages own: the claims' and the known
        set's, as the known set stood before the list election.
    :param ran: Whether it searched at all.
    :param matches: Its rows, the list's readings elected and the twins read.
    :param election: The list election's outcome, where it searched.
    :param twin_records: The twins it read, by peak.
    :param snapshot: What it scored a pattern at, for the run's record.
    :param started: When it started, for its log line.
    """

    remainder: pd.DataFrame
    frame: pd.DataFrame
    columns: list[str]
    mechanism_id_by_notation: dict[str, str]
    scope: dict
    excluded: set[str] = field(default_factory=set)
    ran: bool = False
    matches: pd.DataFrame | None = None
    election: Any = None
    twin_records: dict = field(default_factory=dict)
    snapshot: dict | None = None
    started: float = 0.0


@dataclass
class RunContext:
    """One sample's pass through the stages: what each stage reads and leaves.

    The inputs a caller sets; every other field is a stage's to fill, in the
    order the stages run, and each says which stage fills it.

    :param path: The path this pass is (:class:`AssignmentPath`).
    :param sample: The sample view row.
    :param config: The configuration the stages run under.
    :param run_id: The id every row is stamped with.
    :param keep: Where the persist stage keeps what was judged; its answer is
        :attr:`result`.
    :param run: The run row a run records on as it goes; None for a path that
        writes no run.
    :param decoy_plan: A decoy arm's plan (:class:`~decoy.DecoyPlan`).
    :param notification: The progress a run reports on, if any.
    :param strict_instrument: Whether a file name that names no instrument
        class fails the pass; a path with nobody to report to reads none.
    :param strict_chemistry: Whether a sample bound under no ionization mode
        fails the pass; a person's choice, whose rules read the spectrum
        alone, reads it as declaring no mechanism.
    :param targets: The batch search's representatives in this sample, the
        peaks it may enumerate.
    :param persistent_peak_ids: Those of them whose anchors are persistent,
        which the batch search takes however faint.
    :param explained_peak_ids: The peaks the batch ledger already explains in
        this sample: a member that reads a formula, or one a pre-pass claimed.
        The batch search judges "unexplained" against them as a run does
        against its Stage A and its pre-passes.
    :param given: The readings a path proposes one per member, by the anchor
        whose members they are (``batch_untargeted.Annotation``).
    :param series_by_peak: The batch's series records of given readings, by
        the peak each is proposed on, which the batch serves no reader while
        the series detection measures them
        (``batch_peaks.standing_series_record``): the elect stage stamps them
        as it stamps the ones the batch serves.
    :param chosen: A hand assignment's row, the person's reading already
        measured (``curation``).
    :param recorded: The run config a recorded measurement is read off; None
        reads the sample's latest in-app run's. A person's choice is levelled
        with the facts it holds (``level_inputs.recorded_facts``).
    :param notation_by_id: The mechanisms' notations a person's choice is
        levelled with (``relevel.notations``).
    :param recorded_artifact_peak_ids: The peaks the run a person's choice is
        made on claimed as the detector's ringing, which its spectrum's rules
        read as neither a line nor an absence; None reads the claim stage's.
    :param held_peak_ids: The peaks the batch claimed for the source in this
        sample (a water-ladder rung, a known species): no given reading is
        elected on them, as on the claim stage's own
        (``batch_rejudge.rejudge_sample``).
    :param floors: The tier a batch decision proposes its given reading at,
        by the peak it is proposed on: a listed compound the batch decided
        present, at candidate. The elect stage raises the reading to it, and
        so does a re-score at the refit's model (``judging_loop.rescore_rows``):
        the caps may lower it again, but the evidence alone does not keep it
        below.
    :param kept: What the batch's pass measured of the sample's given
        readings, scored again only at other inputs (``kept_measurement``).
    """

    path: AssignmentPath
    sample: Any
    config: PeakAssignmentConfig
    run_id: str
    keep: Callable[[RunContext], Awaitable[Any]] | None = None
    run: Any = None
    decoy_plan: DecoyPlan | None = None
    notification: UserNotification | None = None
    strict_instrument: bool = True
    strict_chemistry: bool = True
    targets: frozenset[str] = frozenset()
    persistent_peak_ids: frozenset[str] = frozenset()
    explained_peak_ids: frozenset[str] = frozenset()
    given: dict[str, Any] = field(default_factory=dict)
    series_by_peak: dict[str, dict] = field(default_factory=dict)
    chosen: list[dict] = field(default_factory=list)
    recorded: dict | None = None
    notation_by_id: dict[str, str] = field(default_factory=dict)
    recorded_artifact_peak_ids: frozenset[str] | None = None
    held_peak_ids: frozenset[str] = frozenset()
    floors: dict[str, str] = field(default_factory=dict)
    kept: kept_measurement.KeptMeasurement | None = None
    #: The stages run so far, in order, a round's once per round.
    ran: list[Stage] = field(default_factory=list)
    # -- resolve
    #: What the sample's batch decided about it, read once
    #: (:data:`BATCH_INPUTS`).
    batch: BatchDecisions = field(default_factory=BatchDecisions)
    match_params: Any = None
    peaks_df: pd.DataFrame | None = None
    ionization_setup: dict | None = None
    mechanism_ids: list[str] = field(default_factory=list)
    mechanisms: list = field(default_factory=list)
    secondary_mechanisms: list = field(default_factory=list)
    own_mechanisms: list = field(default_factory=list)
    searched_mechanisms: list = field(default_factory=list)
    instrument_type: str | None = None
    resolved_profile: Any = None
    resolution: Callable[[float], float] | None = None
    source_line_cap: Any = None
    # -- claim
    reagent_rows: list[dict] = field(default_factory=list)
    reagent_peak_ids: set[str] = field(default_factory=set)
    reagent_offset: Any = None
    #: The batch's source ions matched, claimed at the elect stage
    #: (:func:`claims_after_the_known_set`).
    batch_source: SourceIonHits = field(default_factory=SourceIonHits)
    artifact_rows: list[dict] = field(default_factory=list)
    artifact_peak_ids: set[str] = field(default_factory=set)
    # -- propose
    stage_a: list[dict] = field(default_factory=list)
    stage_a_scored: pd.DataFrame | None = None
    stage_a_absent: pd.DataFrame | None = None
    confidence_calibration: dict | None = None
    confidence_curve: Any = None
    mass_accuracy: Any = None
    envelope: Any = None
    listed_formulas: frozenset[str] = frozenset()
    listed_ions: dict = field(default_factory=dict)
    model: MeasurementModel | None = None
    model_recorded: bool = False
    scoring: Any = None
    #: What the spectrum's rules ask lines at; set by :func:`_recorded_measurement`.
    line_gate: LineGate | None = None
    search: SearchProposal | None = None
    seeds: set[tuple[str, str]] = field(default_factory=set)
    #: The listed compounds the batch decided present, proposed for their
    #: peaks beside the known set's readings, by the sample's peak.
    decided: dict[str, ListedDecision] = field(default_factory=dict)
    #: The peaks the known set proposed a reading on before the search's list
    #: election: one of them left without a formula had its reading taken
    #: away (``unexplained.READING_TAKEN_AWAY``).
    proposed_peak_ids: set[str] = field(default_factory=set)
    # -- score
    seeded: Any = None
    unsearched: int = 0
    by_persistence: set[str] = field(default_factory=set)
    fit_by_seed: dict = field(default_factory=dict)
    seeded_frame: judging_loop.SeededFrame | None = None
    rivals: given_rivals.GivenRivals = field(default_factory=given_rivals.GivenRivals)
    #: The 4.15 shortlists measured after the elect stage: the frame, the
    #: winners' peaks each with its formulas, and what the pass did.
    shortlist: tuple | None = None
    # -- elect
    stage_b: list[dict] = field(default_factory=list)
    same_ion_families: int = 0
    #: What became of each listed compound the batch decided present, by its
    #: peak (``batch_decisions.elect_listed``).
    listed_outcomes: dict[str, str] = field(default_factory=dict)
    #: What the batch's decisions did to the rows, by kind and outcome.
    batch_applied: dict = field(default_factory=dict)
    # -- refit, judge, cap
    lines: SpectrumLines | None = None
    judging: judging_loop.Judging | None = None
    judged: Any = None
    fragments: Any = None
    tiering: dict = field(default_factory=dict)
    #: The sample's calibrated window, a fact recorded once the judging
    #: settles (``calibrated_window.record_sample_window``); None where the
    #: path judges nothing.
    window: dict | None = None
    #: The file's instrument class, R(200) of its width model and the class
    #: the reference's level rules give it (``tof_facts.run_instrument_class``),
    #: recorded once the judging settles; None until then.
    instrument_class: dict | None = None
    #: What the level pass stated (``identification_level.apply_levels``),
    #: recorded beside the tiering record; None where the path states none.
    levels: dict | None = None
    #: The name universe the run's committed formulas were read in
    #: (``name_universe.record_name_universe``); None where none was read.
    name_universe: dict | None = None
    #: What the ledger recorded of its unexplained rows, for the run's config
    #: (``unexplained.summary``); set with the ledger's rows.
    unexplained: dict | None = None
    #: Why each representative the batch search leaves without a formula has
    #: none, by its peak (``pipeline.keep_search_rows``).
    unexplained_peaks: dict[str, dict] = field(default_factory=dict)
    #: The run's level space and its rows' competitors
    #: (``level_competitors.record_level_space``); None where none was read.
    level_space: dict | None = None
    # -- ms2
    #: What the MS2 pass read of the sample (``ms2_pass.record_ms2_support``);
    #: None where the path reads none, or the sample's file records none.
    ms2: dict | None = None
    # -- persist
    result: Any = None

    @property
    def claimed_peak_ids(self) -> set[str]:
        """The peaks the claim stage took out of every stage after it, and the
        ones the batch claimed for the source (:attr:`held_peak_ids`)."""
        return self.reagent_peak_ids | self.artifact_peak_ids | self.held_peak_ids

    @property
    def judged_mechanisms(self) -> list:
        """The mechanisms the lists are read and the judging names its rows'
        channels through (``sample_mechanisms.judged_mechanisms``)."""
        return sample_mechanisms.judged_mechanisms(
            self.searched_mechanisms, self.secondary_mechanisms, self.resolved_profile
        )

    @property
    def inherits(self) -> bool:
        """Whether the measurement model is a decoy's control's."""
        return self.path.measurement is Measurement.CONTROL and (
            self.decoy_plan is not None
        )

    async def progress(self, share: float) -> None:
        """Report how far the pass is, where it reports at all."""
        if self.notification is not None:
            await send_progress_user_notification(self.notification, share)
