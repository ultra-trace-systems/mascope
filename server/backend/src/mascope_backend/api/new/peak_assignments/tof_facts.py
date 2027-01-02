"""The instrument class and the TOF test set, recorded as facts.

The rules are ``mascope_tools.composition.tof_test_set``'s (peaky's contract
at ``v0.11.0b1``, sections 1.2 and 1.3; ``docs/dev/assignment_levels.md``,
"The fact map", the run and the source). What this records, with no verdict:

- **On each run** (:func:`run_instrument_class`), in its measurement model
  record under :data:`INSTRUMENT_CLASS`: R(200) of the file's width model, the
  class it gives, the file's type, and whether the run is assessed on its
  own: only an Orbitrap-class file is.
- **On the batch's pass**, by its level stage (:func:`record_tof_test_set`):
  the batch's class and R(200), the median of its samples' (``instrument``);
  on a TOF-class batch the residual axis pooled from its TOF files'
  calibration records (``axis``); whether the batch is assessed (Orbitrap
  class, or TOF class with a fitted axis) and why not; on a bromide TOF batch
  the nitrate carry-over probe (``carryover``); the siloxane-step chains of
  the batch's Si readings (``silicon``).
- **On each batch peak that reads a formula**, on a TOF batch with a fitted
  axis, under ``provenance.tof_test_set`` (:data:`TOF_TEST_SET_KEY`), read
  at its pooled m/z (its members' median): its position uncertainty over its
  members, its window and its mono ion's z in it, ``tof_off_window``,
  ``tof_below_span``, ``tof_above_span`` and ``tof_extrapolated``; its
  nominal lines as a TOF reads them; for an Si reading, the chain it sits
  on; the HNO3 twins among its decompositions, which its split holds beside
  the members' own; and whether it was read through an acid-cluster channel
  (ion-only). The consensus keeps the record
  while it names that reading (``batch_peaks.compute_consensus``).

"Assigned" on the silicon chain is decision MAS-1710's 1C: a member
committing the batch peak's reading at evidence (fit x plausibility)
``tof_test_set.ASSIGNED_EVIDENCE`` or above that no 5b setter names. The
evidence and the plausibility are the ones the member's run stored, graded in
its windows, as the lowconf fact reads them. The setters are asked here as the decision lists them: the plausibility floor,
``oxygen_lattice``, ``carbon_free`` and ``oxygen_free_cluster`` (each spared
as ``formula_shape.exempt`` spares it), the mass gate's z past
``mass_gate.BELOW_ASSIGNABILITY_Z``, and a refused fluorine count whose CF2
ladder a line refutes (``fluorine_facts.read_fluorine``). The z and the ladder
are facts of the spectrum, asked of a list-named row too.

The identification level reads it (``level_inputs``, ``batch_level``), and it
moves no member or tier.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Optional

import numpy as np
from sqlalchemy import select

from mascope_backend.api.new.peak_assignments.batch_lock import _acquire_batch_fold_lock
from mascope_backend.api.new.peak_assignments.batch_peak_terms import mz_from_delta
from mascope_backend.api.new.peak_assignments.batch_runs import touch_ledger
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    TOF_TEST_SET_KEY,
    batch_checks_record_reads,
)
from mascope_backend.api.new.peak_assignments.batch_window import reads_a_formula
from mascope_backend.api.new.peak_assignments.calibrated_window import _exact_mz
from mascope_backend.api.new.peak_assignments.fluorine_facts import (
    CF2_LADDER,
    FLUORINE,
    read_fluorine,
)
from mascope_backend.api.new.peak_assignments.mass_gate import (
    BELOW_ASSIGNABILITY_Z,
    is_committed,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    _latest_in_app_run,
    _recorded_sample_model,
)
from mascope_backend.api.new.peak_assignments.peak_facts import PEAK_FACTS, SPLIT
from mascope_backend.api.new.peak_assignments.row_sources import named_by_a_list
from mascope_backend.api.new.peak_assignments.row_terms import (
    MEASUREMENT_MODEL_KEY,
    REFERENCE_IDENTITIES_COL,
    ROLE_M0,
)
from mascope_backend.api.new.peak_assignments.split_facts import batch_grid
from mascope_backend.db import (
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMechanism,
    PeakAssignment,
    Sample,
    async_session,
)
from mascope_file.name import get_instrument_type
from mascope_tools.composition.decompositions import SplitSpace, decompositions
from mascope_tools.composition.formula_shape import PLAUSIBILITY_FLOOR, exempt
from mascope_tools.composition.heuristic_filter import (
    formula_plausibility,
    oxygen_free_cluster,
)
from mascope_tools.composition.implausibility import implausible_signatures
from mascope_tools.composition.profiles import get_reagent_profile
from mascope_tools.composition.tof_test_set import (
    ASSIGNED_EVIDENCE,
    CARRY_CLUSTER_MIN_OCC,
    CARRY_PROBE_NEUTRALS,
    CLASS_ORBITRAP,
    CLASS_TOF,
    K_SIGMA,
    NITRATE_ION,
    SI_CHAIN_MIN,
    SILOXANE_STEP,
    TofAxis,
    batch_class,
    calibration_points,
    carries,
    carryover,
    fit_residual_axis,
    instrument_class_record,
    is_acid_cluster,
    pool_files,
    read_position,
    siloxane_chain_of,
    step_components,
    thresholds,
    tof_lines,
    twin_channels,
)
from mascope_tools.composition.utils import formula_identity


#: The key a run's measurement model record holds its instrument class under.
INSTRUMENT_CLASS = "instrument_class"
#: The reagent whose batches the carry-over probe reads.
BROMIDE = "Br"
#: The setters' names, as the tier's reasons spell the rules they stand for;
#: the ladder's as the contract names it.
SETTER_PLAUSIBILITY = "plausibility_floor"
SETTER_OXYGEN_FREE_CLUSTER = "oxygen_free_cluster"
SETTER_MASS_Z = "mass_z"
SETTER_REFUTED_LADDER = "refuted_fluorine_ladder"
#: Why a batch is not assessed: no sample's run recorded its class yet (they
#: ran before the record); the samples that did have no width model; or a
#: TOF-class batch fitted no axis.
REASON_UNRECORDED = "class_unrecorded"
REASON_NO_WIDTH = "no_width_model"
REASON_NO_AXIS = "no_tof_axis"


# --- the run --------------------------------------------------------------------


def run_instrument_class(resolution: Any, file_type: Optional[str]) -> dict:
    """A run's instrument class (``tof_test_set.instrument_class_record``),
    R(200) read off the file's resolving power where it has one."""
    r200 = None
    if resolution is not None:
        try:
            r200 = float(
                np.asarray(resolution(np.array([200.0])), dtype=float).ravel()[0]
            )
        except Exception:  # noqa: BLE001 - a width model that cannot be read is none
            r200 = None
    return instrument_class_record(r200, file_type)


async def sample_config_of(sample_item_id: str) -> tuple[Optional[dict], Optional[str]]:
    """The measurement model record a sample is read at outside a run (its
    latest completed in-app run's, else the one a run-less pass kept), and
    the reagent profile its run resolved; None for each it lacks."""
    run_id, config = await _latest_in_app_run(sample_item_id)
    if run_id is None:
        config = await _recorded_sample_model(sample_item_id)
    config = config or {}
    model = config.get(MEASUREMENT_MODEL_KEY)
    resolved = config.get("resolved_profile")
    profile = resolved.get("profile") if isinstance(resolved, dict) else None
    return (model if isinstance(model, dict) else None), profile


# --- the batch ------------------------------------------------------------------


def batch_instrument(
    classes: Mapping[str, Optional[dict]], axis: Optional[TofAxis]
) -> dict:
    """The batch's class, R(200) and whether it is assessed.

    :param classes: Each sample's run record (:func:`run_instrument_class`),
        by id; None for a sample whose run recorded none.
    :param axis: The batch's TOF axis, or None.
    :return: ``class`` and ``r200`` (the median of the samples'), the
        samples by their own class (``by_class``, ``none`` for no width
        model), how many recorded none, ``assessed`` and, where it is not,
        ``reason`` (``class_unrecorded`` where no sample recorded one);
        ``tof_test_set``, whether the TOF test set applies.
    """
    recorded = {sid: rec for sid, rec in classes.items() if isinstance(rec, dict)}
    klass, r200 = batch_class(rec.get("r200") for rec in recorded.values())
    tof = klass == CLASS_TOF and axis is not None
    record: dict = {
        "class": klass,
        "r200": r200,
        "samples": len(classes),
        "samples_unrecorded": len(classes) - len(recorded),
        "by_class": dict(
            sorted(
                Counter(rec.get("class") or "none" for rec in recorded.values()).items()
            )
        ),
        "assessed": klass == CLASS_ORBITRAP or tof,
        "tof_test_set": tof,
    }
    if not recorded:
        record["reason"] = REASON_UNRECORDED
    elif klass is None:
        record["reason"] = REASON_NO_WIDTH
    elif klass == CLASS_TOF and axis is None:
        record["reason"] = REASON_NO_AXIS
    return record


def file_type_of(sample: Any, recorded: Optional[dict] = None) -> Optional[str]:
    """A sample's file type: the one its run recorded with its class, else
    read off its file (``mascope_file.name.get_instrument_type``); None where
    neither says."""
    if isinstance(recorded, dict) and recorded.get("file_type"):
        return recorded["file_type"]
    try:
        return get_instrument_type(sample.filename)
    except ValueError:
        return None


def batch_axis(
    samples: Iterable[Any], classes: Optional[Mapping[str, Optional[dict]]] = None
) -> tuple[Optional[TofAxis], dict]:
    """The batch's residual axis, pooled over its TOF files' calibration
    records (``tof_test_set.fit_residual_axis``); a file of another type
    takes no part.

    :param samples: The batch's samples, with ``sample_item_id``,
        ``filename`` and ``mz_calibration``.
    :param classes: Each sample's run record of its class, whose file type
        is read first (:func:`file_type_of`).
    """
    classes = classes or {}
    files = {
        sample.sample_item_id: calibration_points(sample.mz_calibration)
        for sample in samples
        if file_type_of(sample, classes.get(sample.sample_item_id)) == CLASS_TOF
    }
    return fit_residual_axis(files)


def probe_carryover(
    axis: TofAxis, peaks: Sequence[tuple[float, int]], n_samples: int
) -> dict:
    """The nitrate carry-over probe of a bromide TOF batch
    (``tof_test_set.carryover``): the share of the batch's samples holding a
    peak at NO3-, and the probe's nitrate clusters held by
    ``CARRY_CLUSTER_MIN_OCC`` of them, each looked for in the axis's window
    at its m/z.

    :param axis: The batch's axis.
    :param peaks: The batch's peaks: their pooled m/z and how many samples
        hold each.
    :param n_samples: The batch's samples.
    """

    def share_at(ion: str) -> Optional[float]:
        exact = _exact_mz(ion)
        if exact is None or n_samples <= 0:
            return None
        mu, sigma = axis.centre(exact), axis.sigma_at(exact)
        lo = exact * (1 + (mu - K_SIGMA * sigma) * 1e-6)
        hi = exact * (1 + (mu + K_SIGMA * sigma) * 1e-6)
        held = max((n for mz, n in peaks if lo <= mz <= hi), default=0)
        return held / n_samples

    located = [
        neutral
        for neutral in CARRY_PROBE_NEUTRALS
        if (share := share_at(f"{neutral}NO3-")) is not None
        and share >= CARRY_CLUSTER_MIN_OCC
    ]
    return carryover(share_at(NITRATE_ION), located)


# --- silicon: "Assigned" as facts (decision MAS-1710, 1C) ------------------------


def _number(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) else None


def _stored(row: Mapping[str, Any], key: str) -> Optional[float]:
    provenance = row.get("provenance")
    return _number(provenance.get(key)) if isinstance(provenance, dict) else None


def evidence_of(row: Mapping[str, Any]) -> Optional[float]:
    """A committed row's evidence, fit x plausibility: the one its run
    stored (``provenance.evidence``), graded in the run's windows, as the
    lowconf fact reads it (``batch_level``); computed again off its fit and
    its formula (``engine.evidence_for``) only for a row that stores none."""
    stored = _stored(row, "evidence")
    if stored is not None:
        return stored
    fit = row.get("fit_score")
    if fit is None:
        return None
    try:
        return float(fit) * float(
            formula_plausibility(str(row.get("assigned_formula")))
        )
    except Exception:  # noqa: BLE001 - plausibility fails open, as the engine's does
        return float(fit)


def plausibility_of(row: Mapping[str, Any]) -> Optional[float]:
    """A row's plausibility: the one its run stored, else its formula's;
    None for a formula that cannot be read."""
    stored = _stored(row, "plausibility")
    if stored is not None:
        return stored
    try:
        return float(formula_plausibility(str(row.get("assigned_formula"))))
    except Exception:  # noqa: BLE001 - an unreadable formula is never demoted
        return None


def setters_of(row: Mapping[str, Any], notation: Optional[str]) -> list[str]:
    """The 5b setters of decision MAS-1710's answer that name a committed
    row, each asked as ``formula_shape.exempt`` asks it: a list-named row is
    spared the composition rules and asked the ion rules, its z and its
    refuted CF2 ladder. The floor reads the row's plausibility
    (:func:`plausibility_of`)."""
    formula = row.get("assigned_formula")
    listed = named_by_a_list(dict(row))
    named = []
    plausibility = plausibility_of(row)
    if plausibility is not None and plausibility < PLAUSIBILITY_FLOOR:
        named.append(SETTER_PLAUSIBILITY)
    named += [
        signature
        for signature in implausible_signatures(formula)
        if not exempt(signature, list_named=listed)
    ]
    if oxygen_free_cluster(formula, notation) and not exempt(
        SETTER_OXYGEN_FREE_CLUSTER, list_named=listed
    ):
        named.append(SETTER_OXYGEN_FREE_CLUSTER)
    provenance = row.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    gate = provenance.get("mass_gate")
    # Where the tier reads it (``tiering``): the gate's z, else the row's.
    z = (gate if isinstance(gate, dict) else {}).get("mass_z", provenance.get("mass_z"))
    try:
        if z is not None and abs(float(z)) > BELOW_ASSIGNABILITY_Z:
            named.append(SETTER_MASS_Z)
    except (TypeError, ValueError):
        pass
    if read_fluorine(formula, provenance.get(PEAK_FACTS)).refuted_by:
        named.append(SETTER_REFUTED_LADDER)
    return named


def assigned_reading(
    rows: Sequence[Mapping[str, Any]], notation: Optional[str]
) -> dict:
    """Whether a batch peak's reading counts as Assigned (1C): some member
    commits it at evidence ``ASSIGNED_EVIDENCE`` or above and no setter
    names that member.

    :param rows: The member rows committing the reading.
    :param notation: The reading's channel.
    :return: ``assigned``, the members that count (``members``), the best
        evidence among them (``evidence``) and the setters naming any
        member at the bar (``setters``).
    """
    counted, best, setters = 0, None, set()
    for row in rows:
        evidence = evidence_of(row)
        if evidence is None:
            continue
        best = evidence if best is None else max(best, evidence)
        if evidence < ASSIGNED_EVIDENCE:
            continue
        named = setters_of(row, notation)
        setters.update(named)
        if not named:
            counted += 1
    return {
        "assigned": counted > 0,
        "members": counted,
        "evidence": None if best is None else round(best, 4),
        "setters": sorted(setters),
    }


def silicon_chains(assigned: Iterable[Optional[str]]) -> list[frozenset[str]]:
    """The siloxane-step chains among the batch's Assigned Si readings."""
    return step_components(
        (f for f in assigned if carries(f, "Si")), SILOXANE_STEP, "Si"
    )


def silicon_record(
    formula: Optional[str], reading: dict, chains: Sequence[frozenset[str]]
) -> dict:
    """An Si reading's chain: the Assigned Si readings of the siloxane-step
    chain it sits on, whether that chain evidences the family
    (``SI_CHAIN_MIN``), and ``tof_silicon``: the reading sits on no such
    chain, which the contract reads as at most 5a."""
    chain = siloxane_chain_of(formula, chains)
    evidenced = len(chain) >= SI_CHAIN_MIN
    return {
        "chain": sorted(chain),
        "chain_assigned": len(chain),
        "evidenced": evidenced,
        "tof_silicon": not evidenced,
        "reading": reading,
    }


# --- a batch peak ---------------------------------------------------------------


def twins_record(
    ion_formula: Optional[str], splits: Sequence[dict], grid: Sequence[str]
) -> Optional[dict]:
    """The HNO3 twins among a batch peak's decompositions: its ion read
    through each twin whose base channel is in the batch's grid, judged in
    the space a member's split record names (``split_facts``). None where
    the grid opens no twin or no member records a space."""
    twins = twin_channels(grid)
    held = [record for record in splits if isinstance(record, dict)]
    if not twins or not held:
        return None
    reading = next((r for r in held if r.get("ion") == ion_formula), held[0])
    space = SplitSpace.from_json(reading.get("space"))
    if space is None:
        return None
    found = decompositions(ion_formula, reading.get("channel"), twins, (), space)
    return {"channels": twins, "readings": found.get("readings") or []}


def peak_record(
    anchor: Any,
    member_mz: Sequence[Any],
    axis: TofAxis,
    *,
    notation: Optional[str] = None,
    r200: Optional[float] = None,
    silicon: Optional[dict] = None,
    twins: Optional[dict] = None,
    run_id: Optional[str] = None,
) -> Optional[dict]:
    """A TOF batch peak's facts (the module's docstring), read at its pooled
    m/z: its members' median (``tof_test_set.pool_files``), as the Orbitrap
    window reads it (``calibrated_window.peak_window``), not at its own
    m/z, which is frozen when it is minted (a seed's exact ion m/z, or its
    first sample's, corrected).

    :param anchor: The batch peak, reading a formula.
    :param member_mz: Its members' m/z.
    :param axis: The batch's axis.
    :param notation: Its consensus channel.
    :param r200: The batch's R(200), which its lines' FWHM is read at.
    :param silicon: Its silicon record, for an Si reading.
    :param twins: Its HNO3 twins (:func:`twins_record`).
    :param run_id: The pass's batch run.
    :return: The record; None where no member has an m/z.
    """
    pooled = pool_files(member_mz)
    if pooled is None:
        return None
    pooled_mz, offsets = pooled
    exact = _exact_mz(anchor.consensus_ion_formula)
    record = {
        "batch_peak_run_id": run_id,
        "ion_formula": anchor.consensus_ion_formula,
        "formula": anchor.consensus_formula,
        "ionization_mechanism_id": anchor.ionization_mechanism_id,
        "members": len(offsets),
        **read_position(axis, pooled_mz, exact, offsets),
        "lines": tof_lines(anchor.consensus_ion_formula, exact, r200),
        "acid_cluster": is_acid_cluster(notation),
    }
    if silicon is not None:
        record["silicon"] = silicon
    if twins is not None:
        record["twins"] = twins
    return record


# --- the step ---------------------------------------------------------------------


async def _write_records(sample_batch_id: str, records: dict[str, dict]) -> int:
    """Replace the batch's records with these, under the fold lock, as the
    window's are written (``batch_window._write_records``).

    :return: How many were left out because their batch peak reads another
        reading by the write.
    """
    left_out = 0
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
        for anchor in anchors:
            record = records.get(anchor.batch_peak_id)
            if record is not None and not batch_checks_record_reads(
                record,
                anchor.consensus_ion_formula,
                anchor.consensus_formula,
                anchor.ionization_mechanism_id,
            ):
                record = None
                left_out += 1
            provenance = dict(anchor.provenance or {})
            if record is None:
                if TOF_TEST_SET_KEY not in provenance:
                    continue
                provenance.pop(TOF_TEST_SET_KEY)
            else:
                provenance[TOF_TEST_SET_KEY] = record
            anchor.provenance = provenance
        await touch_ledger(session, sample_batch_id)
        await session.commit()
    return left_out


async def _load(sample_batch_id: str):
    async with async_session() as session:
        samples = (
            await session.execute(
                select(
                    Sample.sample_item_id, Sample.filename, Sample.mz_calibration
                ).where(Sample.sample_batch_id == sample_batch_id)
            )
        ).all()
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
        occurrences = (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_item_id,
                    BatchPeakOccurrence.mz_delta_ppm,
                    BatchPeakOccurrence.peak_assignment_id,
                )
                .join(
                    BatchPeak,
                    BatchPeak.batch_peak_id == BatchPeakOccurrence.batch_peak_id,
                )
                .where(BatchPeak.sample_batch_id == sample_batch_id)
            )
        ).all()
        notations = dict(
            (
                await session.execute(
                    select(
                        IonizationMechanism.ionization_mechanism_id,
                        IonizationMechanism.ionization_mechanism,
                    )
                )
            ).all()
        )
    return samples, anchors, occurrences, notations


async def _member_rows(ids: Iterable[str]) -> dict[str, dict]:
    """The member rows by id, with the parts of their provenance the
    evidence, the setters and the split read (the evidence and the
    plausibility its run stored, its split record, its fluorine count and what
    refuted its CF2 ladder, the mass gate's z and the row's, the lists that
    name it), not the whole of it."""
    wanted = sorted({i for i in ids if i})
    provenance = PeakAssignment.provenance
    rows: dict[str, dict] = {}
    async with async_session() as session:
        for start in range(0, len(wanted), 1000):
            found = await session.execute(
                select(
                    PeakAssignment.peak_assignment_id,
                    PeakAssignment.role,
                    PeakAssignment.assigned_formula,
                    PeakAssignment.ion_formula,
                    PeakAssignment.ionization_mechanism_id,
                    PeakAssignment.fit_score,
                    provenance[PEAK_FACTS][SPLIT].label("split"),
                    provenance[PEAK_FACTS][FLUORINE].label("fluorine"),
                    provenance[PEAK_FACTS][CF2_LADDER]["refuted_by"].label("refuted"),
                    provenance["mass_gate"]["mass_z"].label("gate_z"),
                    provenance["mass_z"].label("mass_z"),
                    provenance["evidence"].label("evidence"),
                    provenance["plausibility"].label("plausibility"),
                    provenance[REFERENCE_IDENTITIES_COL].label("identities"),
                ).where(
                    PeakAssignment.peak_assignment_id.in_(wanted[start : start + 1000])
                )
            )
            for row in found.mappings():
                row = dict(row)
                fluorine, refuted = row.pop("fluorine"), row.pop("refuted")
                kept: dict = {
                    PEAK_FACTS: {SPLIT: row.pop("split")},
                    "mass_z": row.pop("mass_z"),
                    "evidence": row.pop("evidence"),
                    "plausibility": row.pop("plausibility"),
                    REFERENCE_IDENTITIES_COL: row.pop("identities"),
                }
                gate_z = row.pop("gate_z")
                if gate_z is not None:
                    kept["mass_gate"] = {"mass_z": gate_z}
                if fluorine is not None:
                    kept[PEAK_FACTS][FLUORINE] = fluorine
                if refuted is not None:
                    kept[PEAK_FACTS][CF2_LADDER] = {"refuted_by": refuted}
                rows[row["peak_assignment_id"]] = {**row, "provenance": kept}
    return rows


def commits_reading(row: Optional[dict], anchor: Any) -> bool:
    """Whether a member row commits its batch peak's consensus reading: a
    monoisotopic commit of the consensus formula through its mechanism."""
    return (
        isinstance(row, dict)
        and row.get("role") == ROLE_M0
        and is_committed(row)
        and formula_identity(row.get("assigned_formula"))
        == formula_identity(anchor.consensus_formula)
        and row.get("ionization_mechanism_id") == anchor.ionization_mechanism_id
    )


def _split_of(row: dict) -> Optional[dict]:
    facts = (row.get("provenance") or {}).get(PEAK_FACTS)
    split = facts.get(SPLIT) if isinstance(facts, dict) else None
    return split if isinstance(split, dict) else None


def members_of(anchors: Sequence[Any], occurrences: Sequence[Any]) -> dict[str, list]:
    """Each batch peak's members: their m/z, recovered from their offsets
    from its frozen m/z as the window's step recovers them
    (``batch_peak_terms.mz_from_delta``), and their rows' ids."""
    anchor_mz = {anchor.batch_peak_id: float(anchor.mz) for anchor in anchors}
    members: dict[str, list] = defaultdict(list)
    for batch_peak_id, _sample_id, delta, assignment_id in occurrences:
        if batch_peak_id in anchor_mz:
            members[batch_peak_id].append(
                (mz_from_delta(anchor_mz[batch_peak_id], delta), assignment_id)
            )
    return dict(members)


async def _peak_records(
    anchors: Sequence[Any],
    members: Mapping[str, list],
    notations: Mapping[str, str],
    axis: TofAxis,
    r200: Optional[float],
    run_id: Optional[str],
) -> tuple[dict[str, dict], dict]:
    """Each batch peak's record that reads a formula (:func:`peak_record`),
    and the batch's silicon: its Si readings, how many count as Assigned, and
    the siloxane-step chains among them.

    :param members: Each batch peak's members (:func:`members_of`).
    """
    reading = [a for a in anchors if reads_a_formula(a)]
    members = {a.batch_peak_id: members.get(a.batch_peak_id, []) for a in reading}
    rows = await _member_rows(
        aid for a in reading for _, aid in members[a.batch_peak_id]
    )
    committing = {
        a.batch_peak_id: [
            rows[aid]
            for _, aid in members[a.batch_peak_id]
            if commits_reading(rows.get(aid), a)
        ]
        for a in reading
    }
    grid = batch_grid(_split_of(r) for held in committing.values() for r in held)
    si_readings = {
        a.batch_peak_id: assigned_reading(
            committing[a.batch_peak_id], notations.get(a.ionization_mechanism_id)
        )
        for a in reading
        if carries(a.consensus_formula, "Si")
    }
    chains = silicon_chains(
        a.consensus_formula
        for a in reading
        if si_readings.get(a.batch_peak_id, {}).get("assigned")
    )
    records = {}
    for anchor in reading:
        si = si_readings.get(anchor.batch_peak_id)
        record = peak_record(
            anchor,
            [mz for mz, _ in members[anchor.batch_peak_id]],
            axis,
            notation=notations.get(anchor.ionization_mechanism_id),
            r200=r200,
            silicon=(
                None
                if si is None
                else silicon_record(anchor.consensus_formula, si, chains)
            ),
            twins=twins_record(
                anchor.consensus_ion_formula,
                [_split_of(r) for r in committing[anchor.batch_peak_id]],
                grid,
            ),
            run_id=run_id,
        )
        if record is not None:
            records[anchor.batch_peak_id] = record
    silicon = {
        "readings": len(si_readings),
        "assigned": sum(1 for r in si_readings.values() if r["assigned"]),
        "chains": [sorted(chain) for chain in chains if len(chain) > 1],
    }
    return records, silicon


async def record_tof_test_set(
    sample_batch_id: str, batch_peak_run_id: Optional[str] = None
) -> dict:
    """Record the batch's instrument class and, on a TOF batch with a fitted
    axis, its TOF test set (the module's docstring).

    :return: The step's outcome, whose data is the batch's record.
    """
    samples, anchors, occurrences, notations = await _load(sample_batch_id)
    classes: dict[str, Optional[dict]] = {}
    profiles: set[str] = set()
    for sample in samples:
        model, profile = await sample_config_of(sample.sample_item_id)
        record = (model or {}).get(INSTRUMENT_CLASS)
        classes[sample.sample_item_id] = record if isinstance(record, dict) else None
        if profile:
            profiles.add(profile)
    axis, axis_record = batch_axis(samples, classes)
    instrument = batch_instrument(classes, axis)
    data: dict = {"instrument": instrument, "thresholds": thresholds()}
    if instrument["class"] == CLASS_TOF:
        data["axis"] = axis_record
    records: dict[str, dict] = {}
    if instrument["tof_test_set"]:
        members = members_of(anchors, occurrences)
        records, data["silicon"] = await _peak_records(
            anchors, members, notations, axis, instrument["r200"], batch_peak_run_id
        )
        if any(_reagent(profile) == BROMIDE for profile in profiles):
            # A member per sample: each peak at its pooled m/z, and its members.
            peaks = [
                (pooled[0], len(found))
                for found in members.values()
                if (pooled := pool_files(mz for mz, _ in found)) is not None
            ]
            data["carryover"] = probe_carryover(axis, peaks, len(samples))
    left_out = await _write_records(sample_batch_id, records)
    data.update(peaks_recorded=len(records) - left_out, peaks_moved=left_out)
    off = sum(1 for r in records.values() if r.get("tof_off_window"))
    return {
        "status": "success",
        "message": (
            "Recorded the instrument class of "
            f"{instrument['samples'] - instrument['samples_unrecorded']} of "
            f"{len(samples)} samples: {instrument['class'] or 'none'}"
            + (f" at R(200) {instrument['r200']:,.0f}" if instrument["r200"] else "")
            + (
                f"; the TOF test set on {data['peaks_recorded']} batch peaks, "
                f"{off} outside the axis's window"
                if instrument["tof_test_set"]
                else ("" if instrument["assessed"] else "; not assessed")
            )
            + ". No level moved."
        ),
        "data": data,
    }


def _reagent(profile: Optional[str]) -> Optional[str]:
    try:
        return get_reagent_profile(str(profile)).reagent_formula
    except (KeyError, ValueError):
        return None


__all__ = [
    "INSTRUMENT_CLASS",
    "assigned_reading",
    "batch_axis",
    "batch_instrument",
    "commits_reading",
    "evidence_of",
    "file_type_of",
    "members_of",
    "peak_record",
    "plausibility_of",
    "probe_carryover",
    "record_tof_test_set",
    "run_instrument_class",
    "sample_config_of",
    "setters_of",
    "silicon_chains",
    "silicon_record",
    "twins_record",
]
