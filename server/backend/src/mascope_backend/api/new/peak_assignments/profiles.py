"""Resolving a run onto an assignment profile, and recording what it resolved to.

The presets themselves are library data
(``mascope_tools.composition.profiles``); this module is the seam between them
and a run: it decides which preset a sample gets, turns the pair into the
untargeted stage's search parameters, and produces the snapshot that goes on the
run so the answer is reproducible.

Why resolution rather than configuration (decision 1 of the assignment quality
plan): the reagent chemistry is already recorded in the deployment, as the
mechanism panel of the sample's ionization mode. A mode carrying ``[M+Br]-`` is
a bromide source whatever anyone types, so the engine reads the panel instead of
asking. A run may still name a profile explicitly, and naming ``none`` is what
turns the whole layer off - the identity profile reproduces the grid and window
the engine used before profiles existed.

The resolved content, not the name, is what lands in ``PeakAssignmentRun.config``:
a run whose profile said ``auto`` has to stay comparable with one run months
later, after the presets have been revised or a mode's mechanisms edited.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace

from mascope_backend.api.new.cheminfo.utils import to_explicit_isotope_format
from mascope_backend.api.new.peak_assignments.config import (
    DEFAULT_PROFILE,
    PeakAssignmentConfig,
)
from mascope_backend.api.new.peak_assignments.environments import (
    UNTAGGED,
    EnvironmentReading,
)
from mascope_tools.composition.formula_shape import graded_in
from mascope_tools.composition.measurement_model import MeasurementModel
from mascope_tools.composition.mechanism_notation import mechanism_key
from mascope_tools.composition.models import (
    CompositionSearchConfig,
    HeuristicFilterConfig,
)
from mascope_tools.composition.profiles import (
    FITTED_WINDOW_INSTRUMENTS,
    IDENTITY_PROFILE_NAME,
    ChemistryContext,
    ReagentProfile,
    detect_reagent_profile,
    fitted_window_ppm,
    get_chemistry_context,
    get_reagent_profile,
    nox_skeleton_applies,
    resolve_element_ranges,
    resolve_fallback_sigma_ppm,
    resolve_mz_precision_ppm,
)
from mascope_tools.composition.reagents import (
    ChannelEvidence,
    detect_channels,
    evidence_records,
    present_notations,
    secondary_channels,
)


#: The config value asking the engine to work the profile out for itself. The
#: default, because a deployment that has configured its ionization modes has
#: already said what its chemistry is. Defined with the model that validates it.
AUTO = DEFAULT_PROFILE

#: The key the resolved profile is snapshotted under in ``run.config``. Beside
#: the requested config rather than replacing it: the request says what was
#: asked for ("auto"), the snapshot says what that meant on the day.
RESOLVED_PROFILE_KEY = "resolved_profile"

#: Where a resolved value came from, recorded per field in the snapshot so a
#: reader can tell a profile default from an explicit override without
#: re-deriving either.
SOURCE_PROFILE = "profile"
SOURCE_CONFIG = "config"

#: The window's source where the sample's own fitted width bounded the
#: instrument class's (step 3.6, :func:`with_fitted_window`).
SOURCE_FITTED_WIDTH = "fitted_width"

#: Where a context named on the data came from (step 3.6): the sample's batch,
#: or its dataset. A run on ``auto`` reads the batch's before the dataset's,
#: and either before the reagent profile's default.
SOURCE_BATCH = "batch"
SOURCE_DATASET = "dataset"

#: Where the context came from when a run on ``auto`` took the one context the
#: sample's environments name (``docs/dev/sample_filters_and_metadata.md``,
#: 4.6): after the batch's and the dataset's, before the profile's default.
SOURCE_ENVIRONMENT = "environment"


@dataclass(frozen=True)
class NamedContext:
    """The chemistry context a sample's batch and its dataset name.

    A dataset or a batch names the context its samples were drawn from once
    (``Dataset.chemistry_context``, ``SampleBatch.chemistry_context``), so a
    chamber experiment is not resolved as ambient air because nothing told
    the run otherwise.

    :param batch: The context the sample's batch names, or None.
    :param dataset: The context the batch's dataset names, or None.
    """

    batch: str | None = None
    dataset: str | None = None

    def named(self) -> tuple[str, str] | None:
        """The context a run on ``auto`` takes, and where it was named.

        :return: ``(name, source)``, the batch's before the dataset's; None
            where neither names one.
        """
        if self.batch:
            return self.batch, SOURCE_BATCH
        if self.dataset:
            return self.dataset, SOURCE_DATASET
        return None

    def record(self) -> dict:
        """What the run records of it, whichever it took."""
        return {SOURCE_BATCH: self.batch, SOURCE_DATASET: self.dataset}


@dataclass(frozen=True)
class ResolvedProfile:
    """One run's chemistry, resolved: the presets and what they imply.

    :param profile: The reagent profile the sample resolved to.
    :param context: The chemistry context that goes with it.
    :param element_ranges: The neutral grid the untargeted stage enumerates.
    :param mz_precision_ppm: The untargeted stage's m/z window.
    :param fallback_sigma_ppm: The width the fit score's mass term falls back to
        where nothing has fitted the sample's own - the Gaussian sigma, not a
        second window. An order of magnitude tighter than ``mz_precision_ppm``
        on an Orbitrap, and a different statement: the window says where to
        look, this says how well a hit has to agree once it is there.
    :param requested_profile: What the run config asked for (``"auto"`` or a
        name), kept so the snapshot records the question as well as the answer.
    :param requested_context: The same for the context.
    :param element_ranges_source: :data:`SOURCE_PROFILE` when the grid came from
        the presets, :data:`SOURCE_CONFIG` when the run overrode it.
    :param mz_precision_source: The same for the window.
    :param channel_evidence: What the sample's spectrum said about each of the
        profile's secondary channels - present or not, and on what.
    :param unavailable_channels: Channels the spectrum showed but the
        deployment has no mechanism row for, so they could not be searched.
    :param mode_channels: The notations the sample's ionization mode declares
        itself. A secondary channel the mode also declares is searched once,
        through the mode's mechanism, and stays secondary.
    :param context_source: Where the context came from: :data:`SOURCE_CONFIG`
        when the run named it, :data:`SOURCE_BATCH` or :data:`SOURCE_DATASET`
        when the run asked ``auto`` and the data named one,
        :data:`SOURCE_ENVIRONMENT` when the sample's environments named one,
        and :data:`SOURCE_PROFILE` when it fell to the reagent profile's
        default.
    :param named_context: What the sample's batch and dataset named, whether
        or not the run took it.
    :param fitted_window: Where the sample's fitted width bounded the
        window (:data:`SOURCE_FITTED_WIDTH`): the class's window it bounded,
        and the width, centre and multiple it was bounded at. None otherwise.
    :param nox_skeleton: Whether the run reads the carbon skeleton of an
        organonitrate in the context's windows and the implausibility
        signatures (``profiles.nox_skeleton_applies``, step 3.6).
    :param given_channels: Secondary channels the sample's spectrum did not
        open that a batch decision measured on it reads through
        (``sample_mechanisms.given_secondary_channels``). The pass that
        measures it judges such a reading as an opened channel's, as a run of
        the sample that opened the channel does (MAS-1039).
    :param environments: What the environments of the sample's batch say
        (``environments.EnvironmentReading``): the regimes Stage A reads the
        lists under, and the contexts the sample's own name.
    :param lists_read: Each active compound source and whether the run reads
        it (``mascope_reference.known.sources_read``), as the snapshot names
        them; None where the run did not read them, as a resolution outside a
        run does not.
    """

    profile: ReagentProfile
    context: ChemistryContext
    element_ranges: str
    mz_precision_ppm: float
    fallback_sigma_ppm: float
    requested_profile: str
    requested_context: str
    element_ranges_source: str
    mz_precision_source: str
    channel_evidence: tuple[ChannelEvidence, ...] = ()
    unavailable_channels: tuple[str, ...] = ()
    mode_channels: tuple[str, ...] = ()
    context_source: str = SOURCE_PROFILE
    named_context: NamedContext = NamedContext()
    fitted_window: dict | None = None
    nox_skeleton: bool = False
    given_channels: tuple[str, ...] = ()
    environments: EnvironmentReading = UNTAGGED
    lists_read: tuple[dict, ...] | None = None

    @property
    def regimes(self) -> frozenset[str] | None:
        """The regimes Stage A reads the reference lists under; None reads
        every list (``environments.EnvironmentReading.regime_set``)."""
        return self.environments.regime_set

    @property
    def minor_channels(self) -> frozenset[str]:
        """The secondary channels this run searches, held to what one is.

        A channel the profile opens reaches this set only if the sample's
        spectrum showed its carrier *and* the deployment can express it as a
        mechanism; the two conditions are recorded separately, so a run says
        which of the two an absent channel failed.

        A channel the mode declares reaches it whatever the spectrum said, where
        the profile names it secondary and says so holds for a declared one
        (``SecondaryChannel.declared_stays_secondary``). Declaring carbonate
        lets the run search and match through it; it does not make an
        opportunistic reagent the mode's own. So an uncorroborated winner
        through it is still capped at candidate, a tie still goes to the mode's
        other channels, and the snapshot still lists it. Where the profile says
        otherwise - proton transfer declared beside the electron transfer of
        a charge-transfer source - the declared channel is the mode's own and
        stays out of this set, whatever the spectrum said.

        A channel a batch decision measured through (:attr:`given_channels`)
        is in it as one the spectrum opened.
        """
        unavailable = set(self.unavailable_channels)
        opened = {
            notation
            for notation in present_notations(self.channel_evidence)
            if notation not in unavailable
        } | set(self.given_channels)
        declared = set(self.mode_channels)
        channels = secondary_channels(self.profile.name)
        held = {c.notation for c in channels if c.declared_stays_secondary}
        own = {c.notation for c in channels if not c.declared_stays_secondary}
        return frozenset((opened | (held & declared)) - (own & declared))

    @property
    def partner_gated_channels(self) -> frozenset[str]:
        """The minor channels whose readings stand only with a partner.

        A subset of :attr:`minor_channels`: a channel the profile marks
        ``needs_partner`` that this run searches. The engine reads it after
        the judged ledger (``partner_gate.apply_partner_gates``).
        """
        gated = {
            channel.notation
            for channel in secondary_channels(self.profile.name)
            if channel.needs_partner
        }
        return frozenset(gated & self.minor_channels)

    @property
    def added_channels(self) -> frozenset[str]:
        """The secondary channels the run adds to the mode's own mechanisms.

        The minor channels the mode does not declare. One it declares is
        already searched through the mode's mechanism, and searched again it
        would propose every neutral through it twice.
        """
        return self.minor_channels - set(self.mode_channels)

    def heuristics_config(self, *, use_senior: bool = True) -> HeuristicFilterConfig:
        """The heuristic filter this run's context implies.

        The context's ratio windows ride along, refusing nothing unless the
        context opts in to the gate (``ChemistryContext.windows_gate``): they
        grade the run's formulas (:meth:`graded`). A context that constrains
        no ratio (``none``, and every profile that defaults to it) leaves the
        filter exactly as it was before profiles existed.

        :param use_senior: Whether to apply the Senior feasibility cut, which
            the peak-centric engine always does.
        :return: The filter configuration.
        """
        return HeuristicFilterConfig(
            use_senior=use_senior,
            context_ratio_windows=self.context.ratio_windows(),
            context_nox_skeleton=self.nox_skeleton,
            context_windows_gate=self.context.windows_gate,
        )

    def graded(self) -> AbstractContextManager[None]:
        """Grade every formula of the run in its context's ratio windows.

        A floored factor of the plausibility (decision MAS-979, #3188), read
        by every reader of it inside the block
        (``formula_shape.graded_in``), with the carbon skeleton of an
        organonitrate where the run reads one. The neutrals the run's
        reference lists name are left out once the run has read its lists
        (``formula_shape.spare_listed``, decision MAS-1280).

        Read off the run's own :meth:`snapshot` (:meth:`graded_as`), which the
        run records: a reader outside the run enters the block the run graded
        in from that record, and the two cannot grade one formula two ways.

        :return: The block's context manager.
        """
        return self.graded_as(self.snapshot())

    @staticmethod
    def graded_as(
        snapshot: Mapping | None, listed: Iterable[str] = ()
    ) -> AbstractContextManager[None]:
        """Grade formulas inside the block as the run that recorded ``snapshot``.

        The one way a run's grading is built, for the run itself
        (:meth:`graded`) and for a reader of its rows at request time
        (``model_readers.recorded_grading``): the ratio windows and the
        organonitrate skeleton the snapshot records, which are the ones the
        run graded in. None, or a snapshot recording no windows, grades on the
        universal bands alone, as the identity context ``none`` does.

        :param snapshot: A run's :meth:`snapshot`, or None.
        :param listed: The formula identities of the neutrals its reference
            lists named, which the windows leave out
            (``formula_shape.GradedRun.listed``).
        :return: The block's context manager.
        """
        recorded = snapshot.get("ratio_windows") if snapshot else None
        windows = {
            str(key): (float(window[0]), float(window[1]))
            for key, window in (recorded or {}).items()
        }
        return graded_in(
            windows, bool(snapshot.get("nox_skeleton")) if snapshot else False, listed
        )

    def search_config(self, notations: list[str]) -> CompositionSearchConfig:
        """The finder's configuration for this run.

        The grid is converted to explicit-isotope notation here rather than in
        :func:`resolve_profile`, so what the run records stays the string a
        person would write (``^N0-1``) while the finder gets the one it parses
        (``[15N]0-1``).

        :param notations: The ionization notations to search, already in the
            finder's explicit-isotope form.
        :return: The composition search configuration.
        """
        element_ranges, _ = to_explicit_isotope_format(self.element_ranges)
        return CompositionSearchConfig(
            ionizations=",".join(notations),
            mass_range_ppm=self.mz_precision_ppm,
            element_count_ranges=element_ranges,
            use_unsaturation=True,
            min_unsaturation=-1000.0,
            max_unsaturation=10000.0,
        )

    def snapshot(self) -> dict:
        """What the run records about the chemistry it searched under.

        Everything a later reader needs to know what the run actually did, and
        nothing it would have to look up: the grid and window verbatim, the
        ratio windows that gated candidates, and which of them the run itself
        chose rather than inheriting.

        :return: A JSON-serializable dict.
        """
        return {
            "profile": self.profile.name,
            "profile_label": self.profile.label,
            "requested_profile": self.requested_profile,
            "context": self.context.name,
            "context_label": self.context.label,
            "requested_context": self.requested_context,
            # Where the context came from (config, batch, dataset or profile),
            # and what the sample's batch and dataset named, taken or not.
            "context_source": self.context_source,
            "named_context": self.named_context.record(),
            "element_ranges": self.element_ranges,
            "element_ranges_source": self.element_ranges_source,
            "mz_precision_ppm": self.mz_precision_ppm,
            "mz_precision_source": self.mz_precision_source,
            # Where the sample's fitted width bounded the class's window: the
            # class's window, and the width, centre and multiple it was
            # bounded at. Null where it did not.
            "fitted_window": self.fitted_window,
            "fallback_sigma_ppm": self.fallback_sigma_ppm,
            # The ceiling Stage A put over every reference source's own window;
            # null where the context sets none. Each source's own window is on
            # its row.
            "known_window": (
                None
                if self.context.known_window is None
                else self.context.known_window.to_json()
            ),
            "ratio_windows": {
                key: list(window)
                for key, window in self.context.ratio_windows().items()
            },
            # The formula shapes the context holds only on corroboration, which
            # the tiering pass asks of the search's rows (step 3.6).
            "context_priors": list(self.context.priors),
            # Whether the windows and the implausibility signatures read the
            # carbon skeleton of an organonitrate as well (step 3.6).
            "nox_skeleton": self.nox_skeleton,
            "secondary_channels": sorted(self.minor_channels),
            "partner_gated_channels": sorted(self.partner_gated_channels),
            "channel_evidence": evidence_records(self.channel_evidence),
            "unavailable_channels": list(self.unavailable_channels),
            # The environments of the sample and its batch, the regimes they
            # read the lists under (null: every list), and the id and version
            # of every active list with whether it was read (4.6).
            "environments": self.environments.record(),
            "regimes": (
                None
                if self.environments.regimes is None
                else list(self.environments.regimes)
            ),
            "lists_read": (
                None
                if self.lists_read is None
                else [dict(source) for source in self.lists_read]
            ),
        }


def with_fitted_window(
    resolved: ResolvedProfile,
    *,
    model: MeasurementModel,
    sigmas: float,
    instrument_type: str | None,
) -> ResolvedProfile:
    """Bound a TOF's untargeted window by the sample's measurement model.

    Step 3.6 of the assignment quality plan: on a TOF the 10 ppm class window
    is ten to fourteen of the sample's own widths, and a candidate that far
    from the sample's centre is one the run's mass gate would never let
    stand. Where the model's width is the sample's own fit, the window is
    ``|mu| + sigmas * width`` (``profiles.fitted_window_ppm``), never wider
    than the class's: the model's width, and its centre's farthest distance
    from zero, so a centre that follows m/z is reached at either end. The
    mass gate reads the same model.

    Only the class's own window is bounded: a window the run config names, or
    one a profile pins (the identity profile's 10 ppm), is the run's choice and
    stands.

    :param resolved: The profile resolution.
    :param model: The measurement model the search ranks at
        (``measurement_model.MeasurementModel``); one whose width is the
        class's leaves the window alone.
    :param sigmas: How many widths from the centre a right formula may sit.
    :param instrument_type: The sample's instrument class.
    :return: The resolution with the bounded window, or ``resolved`` itself.
    """
    sigma_ppm = model.width_ppm if model.sigma_ppm is not None else None
    mu_ppm = model.max_abs_centre_ppm()
    if (
        sigma_ppm is None
        or resolved.mz_precision_source != SOURCE_PROFILE
        or resolved.profile.mz_precision_ppm is not None
        or (instrument_type or "").strip().lower() not in FITTED_WINDOW_INSTRUMENTS
    ):
        return resolved
    window = fitted_window_ppm(resolved.mz_precision_ppm, sigma_ppm, mu_ppm, sigmas)
    if window >= resolved.mz_precision_ppm:
        return resolved
    return replace(
        resolved,
        mz_precision_ppm=round(window, 3),
        mz_precision_source=SOURCE_FITTED_WIDTH,
        fitted_window={
            "class_mz_precision_ppm": resolved.mz_precision_ppm,
            "sigma_ppm": round(float(sigma_ppm), 4),
            "mu_ppm": round(model.scoring_mu_ppm, 4),
            # How far from zero the centre reaches anywhere, which the window
            # reaches before any width: the constant centre's distance, or a
            # trend's at the farther end of its coverage.
            "centre_reach_ppm": round(float(mu_ppm), 4),
            "sigmas": float(sigmas),
            "model_version": int(model.version),
        },
    )


def with_secondary_channels(
    resolved: ResolvedProfile,
    mz,
    intensity,
    available_notations,
) -> ResolvedProfile:
    """Decide which of the profile's secondary channels this sample runs.

    The mechanism panel of a deployment says what an operator configured, not
    what the source produces, so neither answers this on its own: the spectrum
    is asked whether the channel's carrier is in it, and the mechanism table
    whether the result can be expressed at all. A channel needs both, and the
    resolution records each separately - "the source does not run it" and "this
    deployment cannot say it" are different facts about a missing channel, and
    only the second is worth fixing by configuration.

    Stage A is untouched throughout: a curated target carries its own ions.

    :param resolved: The profile resolution to extend.
    :param mz: The sample's peak m/z values.
    :param intensity: Their intensities, in the same order.
    :param available_notations: Mechanism notations the deployment holds for
        this sample's polarity, in either notation.
    :return: A new resolution carrying the channel evidence.
    """
    channels = secondary_channels(resolved.profile.name)
    if not channels:
        return resolved
    # The detection window is the reagents module's own, not this run's search
    # window: a cluster ion's mass is known and uncontested, and the acquisitions
    # this runs on put those ions several ppm out.
    evidence = detect_channels(channels, mz, intensity)
    available = {mechanism_key(notation) for notation in available_notations or ()}
    unavailable = tuple(
        notation
        for notation in present_notations(evidence)
        if notation not in available
    )
    return replace(
        resolved,
        channel_evidence=tuple(evidence),
        unavailable_channels=unavailable,
    )


def resolve_profile(
    config: PeakAssignmentConfig,
    mechanism_notations: list[str] | tuple[str, ...] = (),
    instrument_type: str | None = None,
    polarity: str | None = None,
    named_context: NamedContext | None = None,
    environments: EnvironmentReading | None = None,
) -> ResolvedProfile:
    """Resolve one run's assignment profile.

    Pure: everything it reads about the sample arrives as an argument, so the
    resolution is testable without a database and identical on the per-sample
    and batch paths.

    :param config: The run configuration.
    :param mechanism_notations: The sample's ionization mechanism notations, as
        the mechanism table stores them (``"[M+Br]-"``, a legacy ``"+Br-"``
        reading the same), not in the finder's explicit-isotope form - the
        fingerprint is written in the stored notation.
    :param instrument_type: ``"orbi"`` or ``"tof"``, deciding the default m/z
        window and whether an electron-transfer mode is read as the
        charge-transfer source, which is Orbitrap hardware.
    :param polarity: The sample's polarity: a profile it contradicts is never
        chosen, and it decides alone when no mechanism is diagnostic.
    :param named_context: The context the sample's batch and dataset name. A
        run on ``auto`` takes it before the profile's default, the batch's
        before the dataset's; a run that names a context keeps its own, and
        the identity profile keeps ``none``, since naming that profile is how
        a run switches the layer off. A name the library no longer knows is
        passed over for the profile's default rather than failing the run.
    :param environments: What the environments of the sample's batch say. A
        run on ``auto`` whose batch and dataset name no context takes the one
        context the sample's own environments name, before the profile's
        default; none, or several, fall to the default. The identity profile
        keeps ``none`` here too. The regimes ride on the resolution for
        Stage A whatever the context.
    :raises KeyError: The config names a profile or context that does not exist.
    :return: The resolution, ready to configure the search and be snapshotted.
    """
    requested_profile = (config.profile or AUTO).strip()
    requested_context = (config.context or AUTO).strip()

    if requested_profile.lower() == AUTO:
        profile = detect_reagent_profile(
            mechanism_notations, polarity, instrument_type=instrument_type
        )
    else:
        profile = get_reagent_profile(requested_profile)

    named_context = named_context or NamedContext()
    environments = environments or UNTAGGED
    named = named_context.named()
    if named is None and environments.context is not None:
        named = (environments.context, SOURCE_ENVIRONMENT)
    context = None
    if requested_context.lower() != AUTO:
        context = get_chemistry_context(requested_context)
        context_source = SOURCE_CONFIG
    elif named is not None and profile.name != IDENTITY_PROFILE_NAME:
        name, context_source = named
        try:
            context = get_chemistry_context(name)
        except KeyError:
            context = None
    if context is None:
        context = get_chemistry_context(profile.default_context)
        context_source = SOURCE_PROFILE

    if config.formula_ranges is not None:
        element_ranges = config.formula_ranges
        element_ranges_source = SOURCE_CONFIG
    else:
        element_ranges = resolve_element_ranges(profile, context)
        element_ranges_source = SOURCE_PROFILE

    if config.mz_precision_ppm is not None:
        mz_precision_ppm = config.mz_precision_ppm
        mz_precision_source = SOURCE_CONFIG
    else:
        mz_precision_ppm = resolve_mz_precision_ppm(profile, instrument_type)
        mz_precision_source = SOURCE_PROFILE

    return ResolvedProfile(
        profile=profile,
        context=context,
        element_ranges=element_ranges,
        mz_precision_ppm=mz_precision_ppm,
        fallback_sigma_ppm=resolve_fallback_sigma_ppm(instrument_type),
        requested_profile=requested_profile,
        requested_context=requested_context,
        element_ranges_source=element_ranges_source,
        mz_precision_source=mz_precision_source,
        mode_channels=tuple(
            mechanism_key(notation) for notation in mechanism_notations
        ),
        context_source=context_source,
        named_context=named_context,
        nox_skeleton=nox_skeleton_applies(profile, context, instrument_type),
        environments=environments,
    )


@dataclass(frozen=True)
class SampleChemistry:
    """What resolving a group of samples reads, and how many samples share it.

    :param mechanism_notations: The notations of the samples' mode at their
        polarity, as :func:`resolve_profile` takes them.
    :param polarity: The samples' polarity.
    :param samples: How many samples carry this mode at this polarity.
    :param instrument_type: The samples' instrument class (``"orbi"`` or
        ``"tof"``), which decides the m/z window; None when it cannot be read.
    :param environments: What the samples' environments say; the samples of
        one group carry the same environments, so they name the same contexts.
    """

    mechanism_notations: tuple[str, ...]
    polarity: str | None
    samples: int = 1
    instrument_type: str | None = None
    environments: EnvironmentReading = UNTAGGED


def preview_resolutions(
    config: PeakAssignmentConfig,
    chemistries: list[SampleChemistry],
    named_context: NamedContext | None = None,
) -> list[dict]:
    """What a run under this config would search under, one entry per answer.

    A launcher names the chemistry before the run starts, and a batch can hold
    more than one ionization mode, so the answer is a list and samples that
    resolve alike are counted together. The preview says what the mechanisms
    and the instrument class decide - the element grid and the m/z window -
    and nothing else: the secondary channels depend on the spectrum, which a
    preview does not read.

    Samples that reach one chemistry by different ways - a tagged one by its
    environments, an untagged one by the profile's default - are one answer
    too: the ways are counted on it.

    :param config: The run configuration whose profile and context to resolve.
    :param chemistries: The samples, grouped by mode and polarity.
    :param named_context: The context the samples' batch and dataset name; a
        preview reads one batch, or one sample, so they share it.
    :return: One record per distinct resolution, the most samples first.
    """
    previews: dict[tuple[str, str, str, float], dict] = {}
    for chemistry in chemistries:
        resolved = resolve_profile(
            config,
            chemistry.mechanism_notations,
            instrument_type=chemistry.instrument_type,
            polarity=chemistry.polarity,
            named_context=named_context,
            environments=chemistry.environments,
        )
        key = (
            resolved.profile.name,
            resolved.context.name,
            chemistry.polarity or "",
            resolved.mz_precision_ppm,
        )
        preview = previews.get(key)
        if preview is None:
            preview = previews[key] = {
                "profile": resolved.profile.name,
                "profile_label": resolved.profile.label,
                "profile_polarity": resolved.profile.polarity,
                "requested_profile": resolved.requested_profile,
                "context": resolved.context.name,
                "context_label": resolved.context.label,
                "requested_context": resolved.requested_context,
                # Where the samples took the context from, and how their
                # environments named one, taken or not
                # (environments.CONTEXT_*): how many samples each.
                "context_sources": Counter(),
                "environment_contexts": Counter(),
                "element_ranges": resolved.element_ranges,
                "mz_precision_ppm": resolved.mz_precision_ppm,
                "polarity": chemistry.polarity,
                "samples": 0,
            }
        preview["samples"] += chemistry.samples
        preview["context_sources"][resolved.context_source] += chemistry.samples
        preview["environment_contexts"][chemistry.environments.context_reading] += (
            chemistry.samples
        )
    for preview in previews.values():
        sources = preview["context_sources"]
        # The one most of its samples took, for a reader of one source.
        preview["context_source"] = min(sources, key=lambda s: (-sources[s], s))
    # Ties broken on the key, so the order does not follow the database's.
    return [
        previews[key]
        for key in sorted(previews, key=lambda key: (-previews[key]["samples"], key))
    ]
