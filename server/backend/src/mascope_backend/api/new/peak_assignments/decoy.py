"""Decoy runs: the engine re-run on a sample with its chemistry made wrong.

The gate's metrics count agreement with the reference, intrinsic plausibility
and rule outcomes; none of them estimates how many assigned rows a sample would
still get if its chemistry were wrong (``docs/dev/assignment_quality_plan.md``,
step 5.2). A decoy run does: the engine runs again on a sample it has already
assigned, its *control*, with one arm made wrong, and what still reaches
``assigned`` is a bound on what it assigns falsely. The reference engine
validates its own releases with the same two arms (its ``scripts/scorecard.py``):

- **a shifted axis.** Every peak's m/z scaled by a few ppm (9 either way on an
  Orbitrap) or moved by a fraction of a dalton (0.35 on a TOF). The spectrum is
  the same; no true formula is on it. A ppm shift inside the window the run
  searches and matches in is refused, since the true formula stays in reach
  and the arm would be no decoy.
- **swapped adducts.** Every channel of the sample's mode searched through an
  adduct of the same polarity the reagent profile does not declare, and no
  secondary channel opened. The ions are where they were; every neutral read
  off them is wrong, except where the swap re-splits an ion the control already
  reads, which the comparison counts apart (``tooling/assignment_compare``).

Every arm runs at the control's measurement model, as the reference's run at
its calibration: Stage A, the untargeted search, the seeded re-score and the
mass gate read the model the control recorded, unchanged - the version it
scored and capped at, its centre, its width and its line-share tolerance -
never fitted again on the decoy's own rows
(``measurement_model.MeasurementModel.from_run_config``). Those rows are
wrong formulas on a moved axis, and fitted on them a run would measure the
shift back out of the spectrum it was put into, or fail to calibrate and
judge with its mass gate off.

The level reads the control's calibrated window the same way: each row of
the arm is placed, and its competitors counted, in the window the control
recorded (``calibrated_window``), never in one fitted on the arm's own
anchors. Peaky's contract levels a decoy arm in its main run's context, its
window included (``docs/EVIDENCE_LEVELS.md`` §10.4 at ``v0.11.0b1``).
Fitted on the arm's wrong formulas, the window measures their spread
instead of the instrument's: on a demo sample shifted 9 ppm it came out
twice as wide as its control's, and a wider window holds competitors the
instrument's would not. A control that recorded no window leaves the arm to
fit its own, and the arm records which it read.

A shift moves the axis off every formula of the sample, not off the source
that made the spectrum. The two passes that look for the source's own ions,
the secondary channels' carriers and the reagent pre-pass's lines, read the
peaks on the axis as stored (``sample_mechanisms._source_axis``), so a shifted arm
opens the channels its control opened and claims the lines its control
claimed, at the offset its control measured them at; the reference's arms
open the side channels their control recorded too. (The adduct arm moves no
axis, and opens no secondary channel at all.) Read on the moved axis, a dalton shift
would put both out of the passes' 20 ppm reach: the arm would search fewer
channels than its control and offer the stages the source's brightest ions.

Everything here is pure. The service reads the control and the mechanism rows
and runs the arm (``service.decoy_plan``).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace

from pydantic import ValidationError

from mascope_backend.api.new.peak_assignments.config import (
    PeakAssignmentConfig,
    PeakAssignmentDecoy,
)
from mascope_backend.api.new.peak_assignments.envelope_fit import (
    RunEnvelopeFit,
    inherited_envelope_fit,
)
from mascope_backend.api.new.peak_assignments.profiles import (
    RESOLVED_PROFILE_KEY,
    NamedContext,
    ResolvedProfile,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ENVELOPE_TOLERANCE_KEY,
    MEASUREMENT_MODEL_KEY,
)
from mascope_backend.api.new.peak_assignments.run_snapshot import (
    CALIBRATED_WINDOW_KEY,
)
from mascope_tools.composition.measurement_model import (
    LEGACY_SCORING_KEY,
    MeasurementModel,
)
from mascope_tools.composition.mechanism_notation import mechanism_key
from mascope_tools.composition.profiles import get_reagent_profile
from mascope_tools.composition.reagents import secondary_channels


#: The adducts a swapped channel is searched through, per polarity, in the
#: order they are taken: the reference's wrong set first (sodium and ammonium
#: on a positive source, chloride and iodide on a negative one), then one more
#: of each kind so a profile that declares one of those still has a decoy. A
#: mode's channels take them one each, in order, skipping any the profile or
#: the mode declares and any the deployment holds no mechanism row for. The
#: labelled reagents sit a dalton from their unlabelled forms, so they are no
#: wrong adduct, and electron transfer or a proton is a channel most sources
#: make; neither is here.
DECOY_ADDUCTS: dict[str, tuple[str, ...]] = {
    "+": ("[M+Na]+", "[M+NH4]+", "[M+K]+"),
    "-": ("[M+Cl]-", "[M+I]-", "[M+Br]-"),
}

#: Why a decoy cannot run, as the refusal names it.
REFUSED_NO_CONTROL = "the sample has no completed run of this engine to be a decoy of"
REFUSED_NO_SCORING = (
    "its control recorded no measurement model to inherit (a run from before "
    "the one record)"
)


class DecoyRefused(Exception):
    """A decoy that cannot bound its control, and why."""


@dataclass(frozen=True)
class DecoyPlan:
    """What a decoy run inherits from its control, and what it makes wrong.

    :param decoy: The arm, as the request named it.
    :param control_run_id: The run it is a decoy of.
    :param model: The measurement model the control scored and capped at,
        which every stage of the decoy scores and caps at instead of fitting
        its own.
    :param envelope: The envelope tolerance the control scored a line's share
        at, which every fit score of the decoy reads instead of one fitted on
        its own commits (``envelope_fit.inherited_envelope_fit``).
    :param window_ppm: The window a ppm shift had to clear, None for the
        other arms.
    :param mechanisms: For the adduct arm, the mechanism rows each channel is
        searched through instead, in the order the channels were swapped;
        empty for a shift.
    :param swapped: For the adduct arm, each of the mode's channels and the
        adduct it was swapped for, None where none was left to take.
    :param named_context: What the control's batch and dataset named when it
        ran (:func:`recorded_named_context`), which the decoy resolves its
        chemistry under instead of what they name now.
    :param control_source_claims: The peaks the control claimed for the
        source on its batch's word, which the decoy claims and no other
        (``batch_decisions.claim_source_ions``): a run claims them after its
        Stage A, on what its own rows read, and an arm's rows read otherwise.
        None where they were not read, and the arm then asks its own rows.
    :param calibrated_window: The calibrated window the control recorded
        (``calibrated_window.sample_window``), which the decoy's rows are
        placed and levelled in instead of one fitted on its own anchors; None
        where the control recorded none, and the arm then fits its own.
    """

    decoy: PeakAssignmentDecoy
    control_run_id: str
    model: MeasurementModel
    envelope: RunEnvelopeFit
    window_ppm: float | None = None
    mechanisms: tuple[SimpleNamespace, ...] = ()
    swapped: dict[str, str | None] = field(default_factory=dict)
    named_context: NamedContext = NamedContext()
    control_source_claims: frozenset[str] | None = None
    calibrated_window: dict | None = None

    def record(self) -> dict:
        """What the decoy run records about it (:data:`DECOY_ARM_KEY`)."""
        return {
            "arm": self.decoy.arm,
            "control_run_id": self.control_run_id,
            # What every stage was scored at: always the control's model, so
            # a reader comparing the arm with its control compares one
            # calibration with itself.
            "calibration": "control",
            "model_version": int(self.model.version),
            # Where the channels' carriers and the reagent lines were looked
            # for: on the axis as stored, so the arm opens and claims what its
            # control did. A decoy recorded without it looked on the moved one.
            "source_ions": "stored_axis",
            # The window its rows were levelled in: the control's, or its own
            # where the control recorded none. A decoy recorded without it
            # fitted its own.
            "calibrated_window": (
                "control" if self.calibrated_window is not None else "own"
            ),
            "window_ppm": self.window_ppm,
            "swapped_channels": dict(self.swapped) if self.decoy.swap_adducts else None,
        }


def settings_differ(config: PeakAssignmentConfig, control_config: dict) -> list[str]:
    """The settings a decoy changes from its control's, by field name.

    A decoy bounds its control only when it is the same run with one thing
    wrong; a different profile, grid or tier band would make its rate a number
    about another run.

    :param config: The decoy's own configuration.
    :param control_config: The control's stored config.
    :raises DecoyRefused: The control's settings no longer validate, as a
        preset it named that the library has since dropped would not.
    :return: The fields whose values differ, empty when none do.
    """
    try:
        control = PeakAssignmentConfig.model_validate(
            {key: value for key, value in control_config.items() if key != "decoy"}
        ).settings()
    except ValidationError as invalid:
        raise DecoyRefused(
            f"its control's settings no longer validate ({invalid.error_count()} "
            "errors), so no run can share them"
        ) from invalid
    mine = config.settings()
    return sorted(key for key in mine if mine[key] != control[key])


def recorded_named_context(control_config: dict) -> NamedContext:
    """What the control's batch and its dataset named when the control ran.

    A run on ``auto`` takes the chemistry context its batch or dataset names
    (step 3.6), read when it starts, and records what each named. A decoy
    resolves under that record rather than reading them again: renamed since,
    they would put the decoy under another context than its control, and its
    rate would be a number about another run. A control recorded before the
    record names nothing, which is what such a control resolved under: on
    ``auto``, the reagent profile's default.

    :param control_config: The control's stored config.
    :return: The names it recorded.
    """
    snapshot = control_config.get(RESOLVED_PROFILE_KEY)
    named = snapshot.get("named_context") if isinstance(snapshot, dict) else None
    if not isinstance(named, dict):
        return NamedContext()
    return NamedContext(batch=named.get("batch"), dataset=named.get("dataset"))


def context_differs(resolved: ResolvedProfile, control_config: dict) -> str | None:
    """Whether the chemistry a decoy resolved, its reagent profile and its
    context, is not its control's.

    Resolved under its control's settings and the context its control's batch
    and dataset named (:func:`recorded_named_context`), a decoy takes its
    control's profile and context. Where it still does not - the sample's mode
    edited since into another reagent profile, whose default context can bear
    the same name, or a context the library no longer holds - it would search
    other reagent lines, element caps, ratio windows and priors than the run
    it bounds.

    :param resolved: The decoy's resolution.
    :param control_config: The control's stored config.
    :return: Why, where it differs; None where neither does, or the control
        recorded neither.
    """
    snapshot = control_config.get(RESOLVED_PROFILE_KEY)
    if not isinstance(snapshot, dict):
        return None
    profile = snapshot.get("profile")
    if profile is not None and profile != resolved.profile.name:
        return (
            f"it resolves the reagent profile '{resolved.profile.name}', and its "
            f"control searched under '{profile}'"
        )
    recorded = snapshot.get("context")
    if recorded is None or recorded == resolved.context.name:
        return None
    return (
        f"it resolves the chemistry context '{resolved.context.name}', and its "
        f"control searched under '{recorded}'"
    )


def decoy_window_ppm(control_config: dict) -> float | None:
    """How far from a line the control still reached for a formula, in ppm.

    The wider of the window the untargeted stage searched candidates in and
    the window every predicted line was matched in, which is also the one
    Stage A gated its targets at: a shift inside either leaves the true
    formula in reach of one stage, so the arm would be no decoy.

    :param control_config: The control's stored config.
    :return: The window; None where the control recorded neither.
    """
    windows = [
        (control_config.get(RESOLVED_PROFILE_KEY) or {}).get("mz_precision_ppm"),
        _recorded_window(control_config),
    ]
    known = [float(window) for window in windows if window is not None]
    return max(known) if known else None


def recorded_calibrated_window(control_config: dict) -> dict | None:
    """The calibrated window the control recorded beside its measurement
    model (``run_snapshot.measurement_model_record``), or None where it
    recorded none (a run from before the window)."""
    model = control_config.get(MEASUREMENT_MODEL_KEY)
    window = model.get(CALIBRATED_WINDOW_KEY) if isinstance(model, dict) else None
    return dict(window) if isinstance(window, dict) else None


def _recorded_window(control_config: dict) -> float | None:
    """The window the control matched every predicted line in, as its model's
    record says (``engine.scoring_snapshot``), or its older scoring snapshot."""
    model = control_config.get(MEASUREMENT_MODEL_KEY)
    scoring = (
        model.get("scoring")
        if isinstance(model, dict)
        else control_config.get(LEGACY_SCORING_KEY)
    )
    return (scoring or {}).get("mz_tolerance_ppm")


def declared_channels(profile_name: str, mode_notations: Iterable[str]) -> set[str]:
    """Every channel a run of this chemistry could read a peak through.

    The profile's fingerprint, its secondary adducts and its secondary
    channels, and the mode's own: none of them is a wrong adduct, since the
    source makes it.

    :param profile_name: The reagent profile the control resolved to.
    :param mode_notations: The notations of the sample's mode.
    :return: Their comparison keys (``mechanism_key``).
    """
    profile = get_reagent_profile(profile_name)
    notations = [
        *profile.detection,
        *profile.secondary_adducts,
        *(channel.notation for channel in secondary_channels(profile_name)),
        *mode_notations,
    ]
    return {mechanism_key(notation) for notation in notations}


def wrong_adducts(polarity: str, declared: set[str]) -> list[str]:
    """The adducts a channel of this polarity may be swapped for, in order.

    :param polarity: The sample's polarity, ``"+"`` or ``"-"``.
    :param declared: What :func:`declared_channels` says the chemistry makes.
    :return: The notations of :data:`DECOY_ADDUCTS` it does not.
    """
    return [
        notation
        for notation in DECOY_ADDUCTS.get(polarity, ())
        if mechanism_key(notation) not in declared
    ]


def swap_channels(
    channels: Sequence[SimpleNamespace],
    candidates: Sequence[str],
    rows: Sequence[SimpleNamespace],
    fingerprint: Iterable[str] = (),
) -> tuple[tuple[SimpleNamespace, ...], dict[str, str | None]]:
    """Each of the mode's channels, and the wrong adduct it is searched through.

    One each, in order: a mode of two channels searches two wrong adducts, so
    the arm offers the search as many channels as the control had. A channel
    left without one is not searched at all, since searching it as it is would
    let the true chemistry through. The profile's fingerprint channels take
    theirs first, so a channel left without one is never the one most of the
    sample's ions are read through.

    :param channels: The mode's own mechanism rows, of the sample's polarity.
    :param candidates: :func:`wrong_adducts`, in the order they are taken.
    :param rows: The deployment's mechanism rows for those notations.
    :param fingerprint: The profile's ``detection`` notations.
    :return: The rows the arm searches, and each channel's swap by notation.
    """
    by_key = {mechanism_key(row.ionization_mechanism): row for row in rows}
    available = [
        by_key[mechanism_key(notation)]
        for notation in candidates
        if mechanism_key(notation) in by_key
    ]
    first = {mechanism_key(notation) for notation in fingerprint}
    ordered = sorted(
        channels,
        key=lambda row: (
            mechanism_key(row.ionization_mechanism) not in first,
            row.ionization_mechanism,
        ),
    )
    searched = tuple(available[: len(ordered)])
    swapped = {
        channel.ionization_mechanism: (
            searched[index].ionization_mechanism if index < len(searched) else None
        )
        for index, channel in enumerate(ordered)
    }
    return searched, swapped


def plan_decoy(
    decoy: PeakAssignmentDecoy,
    config: PeakAssignmentConfig,
    control_run_id: str | None,
    control_config: dict | None,
) -> DecoyPlan:
    """Check a decoy can bound its control, and take what it inherits.

    The adduct arm's mechanism rows are the service's to read; this plans a
    shift completely and the inheritance of every arm.

    :param decoy: The arm the request names.
    :param config: The decoy run's whole configuration.
    :param control_run_id: The sample's latest completed run of this engine
        that is no decoy, or None.
    :param control_config: That run's stored config.
    :raises DecoyRefused: The decoy would not bound its control, saying why.
    :return: The plan, its mechanisms still to be swapped for the adduct arm.
    """
    if control_run_id is None or control_config is None:
        raise DecoyRefused(REFUSED_NO_CONTROL)
    differ = settings_differ(config, control_config)
    if differ:
        raise DecoyRefused(
            f"a decoy runs at its control's settings, and {', '.join(differ)} "
            f"differ from run '{control_run_id}'"
        )
    # Its own record alone: a control from before the one record kept the
    # model it capped at apart from the one it scored at, and a decoy scores
    # and caps at one.
    model = MeasurementModel.from_record(
        control_config.get(MEASUREMENT_MODEL_KEY),
        control_config.get(ENVELOPE_TOLERANCE_KEY),
    )
    if model is None:
        raise DecoyRefused(REFUSED_NO_SCORING)
    window = None
    if decoy.mz_shift_ppm is not None:
        window = decoy_window_ppm(control_config)
        if window is None:
            raise DecoyRefused(REFUSED_NO_SCORING)
        if abs(decoy.mz_shift_ppm) <= window:
            raise DecoyRefused(
                f"a shift of {decoy.mz_shift_ppm:+g} ppm is inside the "
                f"{window:g} ppm window its control searched and matched in, "
                "so the true formula stays in reach"
            )
    return DecoyPlan(
        decoy=decoy,
        control_run_id=control_run_id,
        model=model,
        envelope=inherited_envelope_fit(control_config.get(ENVELOPE_TOLERANCE_KEY)),
        window_ppm=window,
        named_context=recorded_named_context(control_config),
        calibrated_window=recorded_calibrated_window(control_config),
    )
