"""The measurement model a run recorded, read back where no run is in progress.

The model a sample's latest run recorded (or the one a fold kept for a sample
with no run), the reagent lines' offset read again where none was recorded,
the run's confidence calibration folded back into a row's provenance
(whether its ``p_correct`` is served is ``confidence_served``'s to say), and
the chemistry context a run graded its formulas in (:func:`recorded_grading`).
"""

import asyncio
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime as dt
from datetime import timezone

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from mascope_backend.api.new.peak_assignments.confidence_served import (
    _carries_own_calibration,
    served_detail,
    served_p_correct,
)
from mascope_backend.api.new.peak_assignments.config import (
    IN_APP_ENGINE,
    PEAK_ASSIGNMENT_ENGINE_VERSION,
    PeakAssignmentConfig,
)
from mascope_backend.api.new.peak_assignments.profiles import (
    RESOLVED_PROFILE_KEY,
    ResolvedProfile,
    resolve_profile,
)
from mascope_backend.api.new.peak_assignments.reagent_pass import (
    claim_reagent_peaks,
    reagent_library_for,
)
from mascope_backend.api.new.peak_assignments.row_sources import (
    _float_or_none,
    _score_or_none,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ENVELOPE_TOLERANCE_KEY,
    SOURCE_MANUAL,
    TIERING_KEY,
)
from mascope_backend.api.new.peak_assignments.sample_inputs import (
    _resolution_of,
    load_sample_peaks,
)
from mascope_backend.api.new.peak_assignments.sample_mechanisms import (
    fetch_sample_mechanisms,
)
from mascope_backend.db import (
    PeakAssignment,
    PeakAssignmentRun,
    SampleMeasurementModel,
    async_session,
)
from mascope_file.name import get_instrument_type
from mascope_tools.composition.custom_elements import label_purity
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.heuristic_filter import formula_plausibility
from mascope_tools.composition.mass_accuracy import (
    ReagentOffset,
    SampleMassAccuracy,
    reagent_line_offset,
)
from mascope_tools.composition.measurement_model import MeasurementModel
from mascope_tools.composition.profiles import resolve_fallback_sigma_ppm
from mascope_tools.composition.reagents import REAGENT_LINE_FAMILIES
from mascope_tools.composition.utils import formula_identity


def provenance_with_calibration(
    provenance: dict | None, run_calibration: dict | None
) -> dict | None:
    """Fold the run's confidence calibration back into a row's provenance.

    The engine records ``p_correct`` per row and the curve it came from once per
    run (``PeakAssignmentRun.confidence_calibration``); the detail row is served
    with ``calibrated`` and ``calibration`` beside ``p_correct`` all the same,
    because that is the shape the inspector and the SDK read. Only rows that
    carry a ``p_correct`` key ever had the pair - the database stage's - and a
    row that already states its own is left as it is, on the same test
    :func:`_provenance_scalars` resolves the ledger's flag by.

    :param provenance: The row's stored provenance.
    :param run_calibration: The run's ``confidence_calibration``, or None.
    The served ``p_correct`` is :func:`served_p_correct`'s: None while the
    curve is provisional, with the curve itself still beside it.

    :return: The provenance to serve; a new dict when the pair was folded in
        or the value withheld.
    """
    if not isinstance(provenance, dict) or "p_correct" not in provenance:
        return provenance
    served = served_p_correct(provenance, run_calibration)
    if _carries_own_calibration(provenance):
        if served == provenance.get("p_correct"):
            return provenance
        return {**provenance, "p_correct": served}
    return {
        **provenance,
        "p_correct": served,
        "calibrated": run_calibration is not None,
        "calibration": run_calibration,
    }


def detail_with_calibration(record: dict, run_calibration: dict | None) -> dict:
    """A run row's ``alternatives`` and ``provenance`` as its detail serves them.

    Every ``p_correct`` and corroboration ``boost`` inside them served or
    withheld (:func:`served_detail`), and the run's calibration folded back into
    the provenance (:func:`provenance_with_calibration`). One call for the
    detail read and an edit's answer, so the same row reads the same from both.

    :param record: The row as a dict (``PeakAssignment.to_dict``).
    :param run_calibration: The run's ``confidence_calibration``, or None.
    :return: ``{"alternatives": ..., "provenance": ...}`` to update the record
        with; the record itself is not mutated.
    """
    served = served_detail(record, run_calibration)
    served["provenance"] = provenance_with_calibration(
        served["provenance"], run_calibration
    )
    return served


def _claim_reagent_lines(
    peaks_df: pd.DataFrame,
    resolved_profile: ResolvedProfile,
    *,
    resolution: Callable[[float], float] | None,
):
    """The reagent pre-pass's claim, as every reader of it makes it.

    One call for the run's pre-pass (:func:`_reagent_assignments`) and the
    offset a path with no run reads (:func:`reagent_offset_for`): the claim is
    made at the profile's own m/z precision and the file's own resolving power,
    and a second copy of it is where either would drift apart.

    :param peaks_df: Every observed peak of the sample.
    :param resolved_profile: The chemistry the claim is made under.
    :param resolution: The file's resolving power as a function of m/z
        (:func:`_resolution_of`), at which an ion's isotope line is one peak of
        the file; None where it has none. Required, so no reader leaves it out.
    :return: What :func:`claim_reagent_peaks` claimed, and its calibration.
    """
    return claim_reagent_peaks(
        peaks_df,
        reagent_library_for(resolved_profile.profile.name),
        claim_ppm=resolved_profile.mz_precision_ppm,
        purity=_reagent_purity(resolved_profile),
        resolution=resolution,
    )


def _reagent_purity(resolved_profile: ResolvedProfile) -> float | None:
    """The purity a labelled chemistry's reagent is read at, None unlabelled.

    The sample's setup's, around a run. The profile's own figure is the
    library default a setup starts from; a site's bottle may differ.
    """
    if resolved_profile.profile.label_purity is None:
        return None
    return label_purity("^N")


def _claimed_lines_offset(
    hits, calibration, resolved_profile: ResolvedProfile
) -> ReagentOffset | None:
    """Where the reagent pre-pass's claimed lines put the mass axis.

    :param hits: What :func:`claim_reagent_peaks` claimed.
    :param calibration: What its anchors said; None when there was nothing to
        match.
    :param resolved_profile: The chemistry the pass claimed under, whose class
        width decides whether the offset is beyond it.
    :return: The lines' offset (:func:`reagent_line_offset`), or None for a
        profile with no reagent library.
    """
    # A profile with no reagent library has no pre-pass to ask, which the run
    # records differently from a pass that claimed nothing. The offset is read
    # off the reagent's own ladder and the calibrant beam; the air's ions sit
    # where the axis bends (``REAGENT_LINE_FAMILIES``).
    if calibration is None:
        return None
    return reagent_line_offset(
        (
            hit.mz_error_ppm
            for hit in hits
            if hit.cluster.family in REAGENT_LINE_FAMILIES
        ),
        resolved_profile.fallback_sigma_ppm,
    )


def reagent_offset_for(
    peaks_df: pd.DataFrame,
    resolved_profile: ResolvedProfile,
    *,
    resolution: Callable[[float], float] | None,
) -> ReagentOffset | None:
    """The reagent pre-pass's offset alone, for a path that writes no reagent rows.

    The same claim :func:`_reagent_assignments` makes, at the same precision
    and resolution, so a seeded re-score is centred where a run of the sample
    would be.

    :param peaks_df: Every observed peak of the sample.
    :param resolved_profile: The sample's resolved chemistry.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :return: Where the claimed lines put the axis; None for a profile with no
        reagent library.
    """
    return _claimed_lines_offset(
        *_claim_reagent_lines(peaks_df, resolved_profile, resolution=resolution),
        resolved_profile,
    )


async def _latest_in_app_run(sample_item_id: str) -> tuple[str | None, dict | None]:
    """The sample's latest completed in-app run that is no decoy.

    The run the sample's own result is, as far as this engine is concerned:
    what a seeded re-score outside a run centres at, and what a decoy run is a
    decoy of.

    :param sample_item_id: The sample.
    :return: The run's id and stored config; ``(None, None)`` where the sample
        has none.
    """
    async with async_session() as session:
        row = (
            await session.execute(
                select(
                    PeakAssignmentRun.peak_assignment_run_id, PeakAssignmentRun.config
                )
                .where(
                    PeakAssignmentRun.sample_item_id == sample_item_id,
                    PeakAssignmentRun.status == "completed",
                    # An import's config is the client's own, stored as sent:
                    # it says nothing of where the in-app scorer centred.
                    PeakAssignmentRun.engine == IN_APP_ENGINE,
                    # A decoy scored at its control's centre, on an axis moved
                    # off it: neither is the sample's.
                    PeakAssignmentRun.decoy.is_(None),
                )
                .order_by(PeakAssignmentRun.peak_assignment_run_utc_created.desc())
                .limit(1)
            )
        ).first()
    if row is None:
        return None, None
    run_id, config = row
    return run_id, config if isinstance(config, dict) else {}


async def record_sample_model(sample_item_id: str, record: dict) -> None:
    """Keep the model a run-less pass fitted on a sample: the ingest fold's and
    the batch ledger rebuild's, which have no run to record it on (MAS-725).

    One row per sample, the last such pass's, replacing any before it; a
    reader outside a run takes it where the sample has no completed in-app run
    (:func:`recorded_measurement`).

    :param sample_item_id: The sample.
    :param record: What a run keeps of its model in its config: the model's
        record under ``measurement_model`` and the line-share tolerance's under
        ``envelope_tolerance``; and the environments the sample was read under,
        ``environments`` (``environment_records``).
    """
    now = dt.now(timezone.utc)
    statement = pg_insert(SampleMeasurementModel).values(
        sample_item_id=sample_item_id,
        engine_version=PEAK_ASSIGNMENT_ENGINE_VERSION,
        config=record,
        sample_measurement_model_utc_recorded=now,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[SampleMeasurementModel.sample_item_id],
        set_={
            "engine_version": statement.excluded.engine_version,
            "config": statement.excluded.config,
            "sample_measurement_model_utc_recorded": now,
        },
    )
    async with async_session() as session:
        await session.execute(statement)
        await session.commit()


async def _recorded_sample_model(sample_item_id: str) -> dict | None:
    """What :func:`record_sample_model` kept for a sample, or None."""
    async with async_session() as session:
        return (
            await session.execute(
                select(SampleMeasurementModel.config).where(
                    SampleMeasurementModel.sample_item_id == sample_item_id
                )
            )
        ).scalar_one_or_none()


#: :func:`recorded_measurement` was handed no reagent lines' centre, and
#: claims the lines where it needs them. Distinct from None, a pass's answer
#: for a profile with no reagent library.
CLAIM_REAGENT_LINES = object()


async def recorded_measurement(
    sample,
    config: PeakAssignmentConfig | None = None,
    *,
    recorded: dict | None = None,
    peaks_df: pd.DataFrame | None = None,
    resolved_profile: ResolvedProfile | None = None,
    reagent_offset: ReagentOffset | None | object = CLAIM_REAGENT_LINES,
) -> tuple[dict | None, MeasurementModel, bool]:
    """The measurement model a sample is read at outside a run, and the run
    config it was read off: the one way every reader outside a run reads it.

    The model the sample's latest completed in-app run recorded, read with
    the rest of that run's config in one query, so the width, the centre and
    the line-share tolerance a reader scores at come from one run even when
    another completes meanwhile (``MeasurementModel.from_run_config``; a run
    from before the one record is read at what it scored at). A pin, the
    inspector's evidence and alternatives, the batch search and its
    propagation, the seeded chain's every caller outside a run read it here.

    Where the sample has no completed in-app run, the model the last run-less
    pass fitted on it - the ingest fold, the batch ledger's rebuild - is read
    instead, which it kept per sample (:func:`record_sample_model`). Where
    nothing recorded one, the sample is read as a run whose target library
    fitted nothing reads it: at the instrument class's width, and at the
    reagent lines' centre where they put the axis beyond that width, claimed
    as the run-less ingest fold claims them - the configuration's profile (the
    default's where the caller has none), from the sample's own mechanisms,
    instrument and polarity, over the same peak read.

    :param sample: The sample.
    :param config: The configuration of the pass the caller is part of, whose
        ``profile`` or ``mz_precision_ppm`` may override the default's where
        the lines are claimed; None for a caller with none of its own.
    :param recorded: The run config to read the model off, where the caller
        has read one (a person's choice reads its own run's); None reads the
        sample's latest in-app run's.
    :param peaks_df: The sample's peaks, where the caller has read them.
    :param resolved_profile: The sample's resolved chemistry, where the caller
        has resolved it; ``config`` is then not read.
    :param reagent_offset: The reagent lines' centre, where the caller has
        claimed them (None for a profile with no reagent library); left out,
        they are claimed here where they are needed.
    :return: The run config read (None where the sample has no completed in-app
        run), the model, and whether a record held it (False where it stands
        in for one).
    """
    if recorded is None:
        run_id, recorded = await _latest_in_app_run(sample.sample_item_id)
        if run_id is None:
            recorded = await _recorded_sample_model(sample.sample_item_id)
    try:
        instrument_type = get_instrument_type(sample.filename)
    except ValueError:
        instrument_type = None
    fallback = resolve_fallback_sigma_ppm(instrument_type)
    model = MeasurementModel.from_run_config(recorded, fallback)
    if model is not None:
        return recorded, model, True
    if reagent_offset is CLAIM_REAGENT_LINES:
        if resolved_profile is None:
            _, mechanisms = await fetch_sample_mechanisms(sample)
            resolved_profile = resolve_profile(
                config if config is not None else PeakAssignmentConfig(),
                mechanism_notations=[m.ionization_mechanism for m in mechanisms],
                instrument_type=instrument_type,
                polarity=sample.polarity,
            )
        if peaks_df is None:
            peaks_df = await asyncio.to_thread(load_sample_peaks, sample)
        reagent_offset = await asyncio.to_thread(
            reagent_offset_for,
            peaks_df,
            resolved_profile,
            resolution=await _resolution_of(sample),
        )
    return (
        recorded,
        MeasurementModel.v1(
            SampleMassAccuracy(reagent=reagent_offset),
            fallback,
            EnvelopeTolerance.from_record((recorded or {}).get(ENVELOPE_TOLERANCE_KEY)),
        ),
        False,
    )


async def recorded_model(
    sample, config: PeakAssignmentConfig | None = None, **kwargs
) -> MeasurementModel:
    """:func:`recorded_measurement`'s model alone."""
    _, model, _ = await recorded_measurement(sample, config, **kwargs)
    return model


# --- the chemistry context a run graded in -----------------------------------

#: The key of the formula-shape table's version in a run's tiering record
#: (``tiering``): recorded since the table (MAS-1111), from which a run grades
#: every formula's plausibility in its context's windows
#: (``ResolvedProfile.graded``). A run without it graded on the universal
#: bands alone, whatever context it recorded.
FORMULA_SHAPE_VERSION_KEY = "formula_shape_version"


@dataclass(frozen=True)
class RecordedGrading:
    """The chemistry context a run graded its formulas in, read off its record.

    What a reader of the run's rows at request time reads a formula's
    plausibility and evidence through, so it grades a formula as the run did:
    the plausibility, the evidence and the ranking the inspector shows are the
    ones the run weighed.

    A run graded in its windows stored the plausibility it weighed on its rows
    and their shortlists (``untargeted_rows``, ``engine``), in its block and
    with the neutrals its lists named spared. Where the record carries that
    number for the formula asked about, it is read as stored
    (:meth:`plausibility`): the run's own reading, exact to four decimals.
    Where it carries none, the formula is graded again in the run's recorded
    block (:meth:`graded`), and whether one of the run's lists named it, which
    the windows would have spared, is not known here (:meth:`listed_unknown`).
    Decision MAS-1792.

    :param snapshot: The run's resolved profile (``ResolvedProfile.snapshot``)
        where the run graded in its windows; None grades on the universal
        bands alone, as a run from before the formula-shape table did, an
        import did, and a path with no run records nothing to say otherwise.
    :param listed: The formula identities of the neutrals the record names
        as a reference list's: the windows leave them out, as the run did.
    :param stored: Formula identity to the plausibility the run stored for it
        (:func:`stored_readings`); read only where ``snapshot`` is set, since a
        run from before the table stored a reading on the universal bands,
        which grading again reproduces.
    """

    snapshot: dict | None = None
    listed: frozenset[str] = frozenset()
    stored: Mapping[str, float] = field(default_factory=dict)

    def graded(self) -> AbstractContextManager[None]:
        """The run's block (``ResolvedProfile.graded_as``)."""
        return ResolvedProfile.graded_as(self.snapshot, self.listed)

    def _stored_for(self, formula: str) -> float | None:
        if self.snapshot is None:
            return None
        return self.stored.get(formula_identity(formula))

    def plausibility(self, formula: str) -> float:
        """A formula's plausibility as the run weighed it.

        The number the run stored for it where the record carries one; else
        graded in the run's block (``heuristic_filter.formula_plausibility``,
        which fails open to 1.0 on a formula it cannot parse).

        :param formula: A neutral formula.
        :return: The plausibility, in [0, 1].
        """
        stored = self._stored_for(formula)
        if stored is not None:
            return stored
        with self.graded():
            return float(formula_plausibility(formula))

    def evidence(self, fit_score: float | None, formula: str | None) -> float | None:
        """``fit x plausibility`` at :meth:`plausibility`.

        ``engine.evidence_for``'s product and fail-open, with the plausibility
        the run weighed: the fit alone where there is no formula or it cannot
        be graded, None where there is no fit.

        :param fit_score: The fit, or None.
        :param formula: The neutral formula, or None.
        :return: The evidence, or None.
        """
        fit = _score_or_none(fit_score)
        if fit is None:
            return None
        if not formula:
            return fit
        try:
            return round(fit * self.plausibility(formula), 4)
        except Exception:  # plausibility must never decide whether a write happens
            return fit

    def listed_unknown(self, formula: str | None) -> bool:
        """Whether this reader cannot tell if one of the run's lists named the
        formula's neutral.

        True where the run graded in ratio windows, which spare a listed
        neutral (``formula_shape.GradedRun.grading``), and the record neither
        stores the run's reading of the formula nor marks it as a list's:
        :meth:`plausibility` then grades it in the windows, and a neutral the
        run spared reads lower than the run weighed it. A context that sets no
        window spares nothing, so there is nothing to not know.

        :param formula: The neutral formula, or None.
        :return: Whether the response should say so.
        """
        if not formula or not (self.snapshot or {}).get("ratio_windows"):
            return False
        key = formula_identity(formula)
        return key not in self.stored and key not in self.listed


def listed_on(
    formula: str | None, provenance: dict | None, alternatives: Iterable | None = ()
) -> frozenset[str]:
    """The neutrals a run's row says a reference list the run read named.

    A row's ``provenance.reference_identities`` names its own formula, and an
    alternative's ``reference_identities`` its formula (``engine``): the run
    took both off the lists it read, so it left both neutrals out of its
    windows. What the row does not mark is not told apart here: a
    formula-only shortlist entry carries no names, listed or not.

    :param formula: The row's assigned formula.
    :param provenance: The row's stored provenance.
    :param alternatives: The row's stored ``alternatives``.
    :return: Their formula identities.
    """
    marked = []
    if isinstance(provenance, dict) and provenance.get("reference_identities"):
        marked.append(formula)
    for entry in alternatives or ():
        if isinstance(entry, dict) and entry.get("reference_identities"):
            marked.append(entry.get("assigned_formula"))
    return frozenset(formula_identity(f) for f in marked if isinstance(f, str) and f)


def stored_readings(
    formula: str | None,
    provenance: dict | None,
    alternatives: Iterable | None = (),
    *,
    source: str | None = None,
) -> dict[str, float]:
    """The plausibility a run stored per formula on one of its rows.

    The row's own ``provenance.plausibility`` for its formula, and each
    shortlist entry's ``plausibility`` for its formula: the run computed both
    in its block (``untargeted_rows``, ``engine``). What a person wrote is left
    out, as graded in no context: a row whose provenance carries a ``manual``
    block or whose ``source`` is ``manual`` (``curation._manual_provenance``),
    and a shortlist entry of the ``manual`` source, a displaced hand edit
    (``row_archive.previous_winner``). The row's reading wins over an entry's
    for the same formula.

    :param formula: The row's assigned formula.
    :param provenance: The row's stored provenance.
    :param alternatives: The row's stored ``alternatives``.
    :param source: The row's ``source``.
    :return: Formula identity to plausibility.
    """
    readings: dict[str, float] = {}

    def keep(named, value, by_hand: bool) -> None:
        plausibility = _float_or_none(value)
        if by_hand or not isinstance(named, str) or not named:
            return
        if plausibility is None or not 0.0 <= plausibility <= 1.0:
            return
        readings.setdefault(formula_identity(named), plausibility)

    held = provenance if isinstance(provenance, dict) else {}
    keep(
        formula,
        held.get("plausibility"),
        source == SOURCE_MANUAL or held.get("manual") is not None,
    )
    for entry in alternatives or ():
        if isinstance(entry, dict):
            keep(
                entry.get("assigned_formula"),
                entry.get("plausibility"),
                entry.get("source") == SOURCE_MANUAL,
            )
    return readings


def recorded_grading(
    run_config: dict | None,
    *,
    listed: Iterable[str] = (),
    stored: Mapping[str, float] | None = None,
) -> RecordedGrading:
    """The grading a run recorded, for a reader of its rows outside the run.

    The run's resolved profile where its tiering record names the
    formula-shape table (:data:`FORMULA_SHAPE_VERSION_KEY`); otherwise none,
    which grades on the universal bands.

    :param run_config: An in-app run's stored config; None for a path with no
        run, or an import, whose config is its client's own.
    :param listed: The neutrals the record names as a list's (:func:`listed_on`).
    :param stored: The plausibilities the run stored on the row read
        (:func:`stored_readings`).
    :return: The grading.
    """
    config = run_config if isinstance(run_config, dict) else {}
    tiering = config.get(TIERING_KEY)
    snapshot = config.get(RESOLVED_PROFILE_KEY)
    graded = (
        isinstance(tiering, dict)
        and tiering.get(FORMULA_SHAPE_VERSION_KEY) is not None
        and isinstance(snapshot, dict)
    )
    return RecordedGrading(
        snapshot if graded else None, frozenset(listed), dict(stored or {})
    )


async def row_grading(session, peak_assignment_id: str | None) -> RecordedGrading:
    """The grading of the run a row belongs to: the row's marked neutrals
    spared, and the plausibilities the run stored on it read as stored.

    For a reader that holds a run row's id and not its run: a batch member
    graded as the run it was folded from (``BatchPeakOccurrence.peak_assignment_id``),
    each member in its own run's context. A member a batch stage re-pointed
    to another formula than its run row's finds no stored reading for it
    unless the row's shortlist holds one, and is graded again in the block.
    Only the two records the grading reads are fetched, never the run's whole
    config.

    :param session: An open session.
    :param peak_assignment_id: The run row, or None.
    :return: The grading; on the universal bands where there is no row, it is
        gone, or its run is an import.
    """
    if not peak_assignment_id:
        return RecordedGrading()
    found = (
        await session.execute(
            select(
                PeakAssignmentRun.engine,
                PeakAssignmentRun.config[TIERING_KEY].label("tiering"),
                PeakAssignmentRun.config[RESOLVED_PROFILE_KEY].label("profile"),
                PeakAssignment.assigned_formula,
                PeakAssignment.source,
                PeakAssignment.provenance["reference_identities"].label("names"),
                PeakAssignment.provenance["plausibility"].label("plausibility"),
                PeakAssignment.provenance["manual"].is_not(None).label("by_hand"),
                PeakAssignment.alternatives,
            )
            .join(
                PeakAssignmentRun,
                PeakAssignmentRun.peak_assignment_run_id
                == PeakAssignment.peak_assignment_run_id,
            )
            .where(PeakAssignment.peak_assignment_id == peak_assignment_id)
        )
    ).first()
    if found is None or found.engine != IN_APP_ENGINE:
        return RecordedGrading()
    return recorded_grading(
        {TIERING_KEY: found.tiering, RESOLVED_PROFILE_KEY: found.profile},
        listed=listed_on(
            found.assigned_formula,
            {"reference_identities": found.names},
            found.alternatives,
        ),
        stored=stored_readings(
            found.assigned_formula,
            {
                "plausibility": found.plausibility,
                "manual": {} if found.by_hand else None,
            },
            found.alternatives,
            source=found.source,
        ),
    )
