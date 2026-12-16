"""The run's own mass calibration, and what a row's distance from it costs.

A sample's committed rows do not scatter around zero ppm; they scatter around
whatever offset that acquisition actually sat at, with whatever spread that
instrument achieved that day. Both are measurable from the run's own output -
the rows it has more than a mass fit for, and the source's own lines the reagent
pre-pass claimed - and once measured, every committed row has a position in
that distribution. ``mass_z`` is that position, and this is where it is put on
the row.

The centre is not always one number. On an Orbitrap the calibration's residual
below about m/z 120 is closer to a constant absolute offset, so in ppm it grows
as 1/mz: on the sparse Orbitrap set the run's commits sit near 0 ppm above m/z
120, at -0.6 to -0.8 at m/z 80-120 and at -1.4 to -1.5 below m/z 80, in every
sample. Where a run's commits demand it, its centre follows
``ppm = a + b * 1000 / mz`` and a row is judged at its own m/z; a run whose
commits do not keeps the constant centre exactly. The width stays one number.

The gate on top of it is deliberately narrow. A row whose isotope envelope the
run confirmed is never demoted: an isotopologue that tracks its parent is a
second place in the spectrum agreeing with the formula, and that is evidence
the mass error does not overrule. Every other commit beyond
:data:`OFF_CALIBRATION_Z` is capped at ``candidate``, and beyond
:data:`BELOW_ASSIGNABILITY_Z` at ``below_assignability`` - a compound of the
workspace's own target library among them. No list's rows anchor the
calibration on the list's word: a list names a compound, not where each of its
lines has to sit, so a row of the target library or a reference mirror anchors
it where an isotopologue tracks it, as a search result does. The target
library's rows once anchored it on their curation alone (MAS-1250 took that
away: a target library is written by the user and can hold anything). The
formula stays on the row either way: what the run is withdrawing is its
confidence, not its reading.

An isotopologue that does not track its parent is not ``assigned`` either,
wherever it sits. Whether it tracks is judged twice. Within the class's
precision it tracks, and corroborates. Beyond that, a line can still miss its
parent by no more than it can deliver - a line near the noise floor is placed
less well than the class's precision says, and a line with another peak close
beside it is pushed off its place - and such a line is in doubt: held at
``candidate``, and never taken lower for a distance its own quality explains.
A line that misses by more than that too is a peak the matching window happened
to reach, capped like any other commit and at ``candidate`` at least.

What this is worth, measured rather than assumed: on the 43-sample gate its
distance cap takes 30 rows - one of them the target library's, which its
curation used to spare - and moves G1 by at most 1.7 points on one set. The
isotopologue verdicts hold 97 lines at candidate, 85 of them in doubt; the
reference engine reads 28 of the 97 as isotopologues of the same formula. That
is not the lever it was designed to be, because the failure it was
designed to catch has already been closed upstream - the finder ranks candidates
on the v2 fit at the sample's own width (step 2.1), so a formula three sigma out
does not win its peak in the first place. The widest mass error on any committed
top-tier Orbitrap row is now 0.92 ppm. The gate stays because a guard that
nothing trips is what a guard looks like when the thing it guards against is
absent, and because the ``mass_z`` it records is what step 2.4's mechanical
tiers read; it is not what will move the agreement metrics.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from mascope_backend.api.models.calibration.config import calibrants_over_cap
from mascope_backend.api.new.peak_assignments.envelope_claims import is_claimed
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_REAGENT,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
    TIER_RANK,
)
from mascope_tools.composition.line_model import (
    TRACKING_WIDTHS,
    nearest_peaks,
    tracks,
)
from mascope_tools.composition.mass_accuracy import (
    MassTrend,
    fit_mass_accuracy,
    fit_mass_trend,
)
from mascope_tools.composition.measurement_model import MeasurementModel, refit_adopts


#: Beyond this many fitted sigma from the run's own centre, an uncorroborated
#: commit is capped at ``candidate``. Three because that is the distance at
#: which a correct assignment stops being a plausible member of the
#: distribution the run's confirmed rows describe.
OFF_CALIBRATION_Z = 3.0

#: And beyond this, ``below_assignability``: at six sigma the row is not a tail
#: of the run's own accuracy under any reading, so what is left is a formula
#: nobody should act on rather than one to look at again.
BELOW_ASSIGNABILITY_Z = 6.0

#: How many of the instrument class's precision an isotopologue's mass error may
#: sit from its parent's and still be read as the same ion: the line model's
#: one bar (``line_model.TRACKING_WIDTHS``, three, measured on the gate).
#:
#: On a TOF no multiple separates the two populations, because a coincidental
#: pairing is spread evenly across the matching window rather than clustered:
#: the same three sets keep 37-46% at one and 77-82% at three. There the test is
#: a purity choice rather than a separation, which is why 2.4 weighs isotope
#: corroboration by instrument class rather than counting it. What the anchors
#: then fit does not move at any of the multiples measured (A +0.02 ppm at 0.12
#: wide throughout, D -0.17 at 0.35 to 0.40), so this number does not decide the
#: calibration - it decides which rows a run calls corroborated, which is the
#: flag step 2.4 reads.

#: The signal-to-noise at which the class's precision describes a line. Below
#: it a line is placed less well, by the square root of how much fainter it is.
#: Measured on the gate's Orbitrap sets, over the isotopologues the reference
#: engine confirms, the child-minus-parent error narrows as 1.15 / sqrt(SNR)
#: ppm - a width of 0.47 ppm at SNR 5-10, 0.30 at 10-20, 0.21 at 20-50 and 0.15
#: above - which is the Orbitrap class's 0.3 ppm at 15.
PRECISION_SNR = 15.0

#: How close another peak has to sit to a line, in the line's own FWHM, to move
#: its centroid. Two lines of one ion 1.3 FWHM apart in theory measured 1.6 to
#: 1.7 FWHM apart on the gate's broad-window nitrate set: the push itself
#: widens the spacing it is judged on, so the reach is taken past it.
OVERLAP_REACH_FWHM = 2.0

#: How far such a peak can push the line, in the line's FWHM, when it is at
#: least as tall as the line; a shorter one pushes in proportion to its height.
#: The 13C2 and 18O lines of that set's strongest ion, about 8.7 ppm wide and
#: about as tall as each other, sit 1.2 to 2.1 ppm off their places.
OVERLAP_PUSH_FWHM = 0.25

#: How an isotopologue's mass error follows its parent's.
#: Inside the class's precision: the two lines measure one axis.
TRACKING_TRACKS = "tracks"
#: Beyond it, but by no more than the line's noise and neighbours explain.
TRACKING_IN_DOUBT = "in_doubt"
#: Beyond that too, or with an error missing on either side.
TRACKING_UNTRACKED = "untracked"

#: The reasons a capped row carries, which is the vocabulary step 2.4's
#: ``tier_reasons`` collects.
REASON_OFF_CALIBRATION = "off_calibration"
REASON_ISOTOPOLOGUE_IN_DOUBT = "isotopologue_in_doubt"
REASON_ISOTOPOLOGUE_UNTRACKED = "isotopologue_untracked"

#: No list's word corroborates a row here: neither the workspace's target
#: library nor a reference mirror. A list names a compound, not where each line
#: of it has to sit, so a row Stage A matched from either is corroborated the way
#: a search result is, by an isotopologue that tracks it
#: (:data:`CORROBORATED_ISOTOPOLOGUE`).
#:
#: A target library's row was once corroborated by its curation (``"curated"``),
#: which anchored the run's refit and spared it nothing else. A target library is
#: written by the user and can hold anything - five of the demo's eight uronium
#: targets named the wrong neutral (MAS-885) - so the plan owner took that away
#: with the list reason and the envelope claim's hold (MAS-1250). A stored run
#: written before still says ``"curated"``, and every reader takes it as it
#: always has: a named corroboration, which is truthy. A reference mirror's row
#: never qualified: on the gate's three TOF sets with the default seed loaded,
#: counting its rows as corroborated widened this fit from 3.0, 4.3 and 2.1 ppm
#: to 7.0, 7.3 and 6.7, because most of a mirror's pairings on a TOF are lines
#: the match window happened to reach.

#: A confirmed envelope: the ion committed a monoisotopic peak AND at least one
#: isotopologue of the same reading whose own mass error TRACKS its parent's, so
#: the spectrum agrees with the formula in more than one place.
#:
#: The tracking test is what makes this mean anything on a crowded spectrum. An
#: isotopologue is paired within the instrument class's matching window - 15 ppm on
#: a TOF - so on a dense TOF spectrum a peak that is nobody's isotopologue lands
#: inside that window by coincidence, and counting it as agreement lets the
#: coincidence corroborate the reading it was matched to. Measured on the gate:
#: the child-minus-parent error is 0.28 to 0.45 ppm wide on the Orbitrap sets
#: with 98-99% of children inside 3 ppm of their parent, and 4.6 to 6.5 ppm wide
#: on the three TOF sets with 37-46% inside it. Two lines of one ion differ only
#: by what centroiding does to each, so the class's own precision is the bar.
CORROBORATED_ISOTOPOLOGUE = "isotopologue"


@dataclass(frozen=True)
class MassCalibration:
    """What the run's corroborated commits and its source's lines measure of
    its mass axis: the fit the measurement model's v2 is made of
    (:meth:`as_model`).

    Distinct from Stage A's measurement (``engine.SampleMassAccuracy``, the
    model's v1), which is fitted before the search on the target library's
    lines. This is measured afterwards, over everything the run went on to
    commit and corroborate and the source's own lines the reagent pre-pass
    claimed: on a sample whose curated library holds two targets the first has
    nothing to say and the second has thousands of rows.

    The centre is :attr:`mu_ppm` unless the run's commits demanded one that
    follows the mass range, which is then :attr:`trend`.
    """

    mu_ppm: float | None = None
    sigma_ppm: float | None = None
    #: Every mass error the centre and width were fitted over.
    anchors: int = 0
    #: Of :attr:`anchors`, the source's own lines the reagent pre-pass claimed
    #: (:func:`reagent_line_errors`); the rest are corroborated commits.
    reagent_anchors: int = 0
    #: The source's monoisotopic lines left out of :attr:`anchors` for being
    #: brighter than the calibrant cap (:class:`SourceLineCap`).
    reagent_capped: int = 0
    #: The centre as a function of m/z, where the run's commits demanded one.
    trend: MassTrend | None = None
    #: Why the run judged at the constant centre instead, once it had one.
    trend_refused: str | None = None
    #: The committed monoisotopic rows the trend was asked of.
    trend_rows: int = 0

    @property
    def measured(self) -> bool:
        """Whether both the centre and the width were fitted. Neither
        substitutes: without a width there is no scale to divide by, and
        without an offset the distance would be measured from a centre the
        run never established - which on a sample sitting 1.2 ppm out
        condemns every row it has."""
        return self.mu_ppm is not None and self.sigma_ppm is not None

    def as_model(self, v1: MeasurementModel) -> MeasurementModel:
        """The run's v1 model refitted on this: the v2 model.

        Its width is floored at v1's, the width the search ranked at
        (``MeasurementModel.width_floor_ppm``): the anchors are the run's best
        corroborated rows, intrinsically its best measured (0.06-0.17 ppm on
        the sparse Orbitrap set), while the rows the gate judges rest on the
        mass fit alone and spread wider (0.36 ppm on the same set). Judged by
        the first population the second loses its tails by construction - it
        demoted 105 rows the reference confirms on that set alone - and a row
        cannot be off calibration for a distance its own search was told to
        accept.
        """
        return v1.v2(
            mu_ppm=self.mu_ppm,
            sigma_ppm=self.sigma_ppm,
            commits=self.anchors - self.reagent_anchors,
            source_lines=self.reagent_anchors,
            source_capped=self.reagent_capped,
            trend=self.trend,
            trend_refused=self.trend_refused,
            trend_rows=self.trend_rows,
        )


def peak_mz(row: dict) -> float | None:
    """The m/z of the peak a row sits on, where it has a usable one."""
    value = row.get("sample_peak_mz")
    if value is None:
        return None
    mz = float(value)
    return mz if np.isfinite(mz) and mz > 0 else None


def is_committed(row: dict) -> bool:
    """Whether a ledger row commits a formula to a peak.

    The pre-passes are not commits and are excluded here rather than filtered by
    their source: a reagent hit and a ringing artifact both name no formula, so
    neither has a mass error that means "this composition is this many ppm out"
    - the reagent row's error is the distance to a cluster ion the run
    deliberately did not assign, and the artifact row has none at all.
    """
    return bool(row.get("assigned_formula")) and row.get("role") in (
        ROLE_M0,
        ROLE_ISO_CHILD,
    )


def tracking_tolerance_ppm(precision_ppm: float) -> float:
    """How far an isotopologue's mass error may sit from its parent's.

    Two lines of one ion are one measurement of one axis: their mass errors
    differ only by what centroiding does to each peak, so a child whose error
    sits further from its parent's than the instrument class can explain is not
    that ion's isotopologue - it is another peak the matching window happened to
    reach. Whether a pair tracks is the line model's test
    (``line_model.tracks``), at this bar.

    :param precision_ppm: The instrument class's precision.
    :return: The bar, ``line_model.TRACKING_WIDTHS`` of it.
    """
    return TRACKING_WIDTHS * float(precision_ppm)


@dataclass(frozen=True)
class LineQuality:
    """How well one peak can place its line.

    :param snr: The peak's own signal-to-noise, where the file records one.
    :param push_ppm: How far the tallest other peak within
        :data:`OVERLAP_REACH_FWHM` of it can move its centroid.
    """

    snr: float | None = None
    push_ppm: float = 0.0

    @property
    def noise_ratio(self) -> float:
        """How much wider this line's own noise makes it, in variance.

        One for a line at or above :data:`PRECISION_SNR` and for a line whose
        noise nobody measured, which the class's precision then describes.
        """
        if self.snr is None or not math.isfinite(self.snr) or self.snr <= 0:
            return 1.0
        return max(1.0, PRECISION_SNR / float(self.snr))


#: A line the run has nothing to read with: the class's precision describes it,
#: and nothing beside it is known to push it.
UNREAD_LINE = LineQuality()


class SpectrumLines:
    """Every peak of one sample, read for how well each can place its line.

    :param peak_ids: The peaks' ids.
    :param mz: Their m/z, in the same order.
    :param intensity: Their intensities, in the quantity the run assigned on.
    :param snr: Their signal-to-noise, or None where the file records none.
    :param resolution: The file's resolving power as a function of m/z, or None
        where the run could not read one. Without it no line is read as pushed.
    :param mz_range: The m/z range the sample measured, ``(low, high)``, as its
        record gives it, moved as its peaks are on a decoy's shifted axis
        (``sample_inputs.measured_mz_range``), or None where it records none.
    """

    def __init__(
        self,
        peak_ids: Sequence,
        mz: Sequence[float],
        intensity: Sequence[float],
        snr: Sequence[float] | None = None,
        resolution: Callable[[float], float] | None = None,
        mz_range: tuple[float, float] | None = None,
    ):
        mz_values = np.asarray(mz, dtype=float)
        order = np.argsort(mz_values, kind="stable")
        self._mz = mz_values[order]
        self._intensity = np.nan_to_num(np.asarray(intensity, dtype=float)[order])
        self._snr = None if snr is None else np.asarray(snr, dtype=float)[order]
        self._ids = [str(peak_ids[index]) for index in order]
        self._position = {peak_id: at for at, peak_id in enumerate(self._ids)}
        self._resolution = resolution
        self._mz_range = mz_range
        self._read: dict[str, LineQuality] = {}

    @classmethod
    def from_peaks(
        cls,
        peaks_df: pd.DataFrame,
        resolution: Callable[[float], float] | None = None,
        mz_range: tuple[float, float] | None = None,
    ) -> SpectrumLines:
        """Read a sample's peak frame, as the service loads it."""
        return cls(
            peaks_df["sample_peak_id"].astype(str).tolist(),
            peaks_df["mz"].to_numpy(),
            peaks_df["intensity"].to_numpy(),
            (
                peaks_df["signal_to_noise"].to_numpy()
                if "signal_to_noise" in peaks_df.columns
                else None
            ),
            resolution,
            mz_range,
        )

    @property
    def widths_known(self) -> bool:
        """Whether the run read the file's resolving power, its lines' widths."""
        return self._resolution is not None

    def fwhm_ppm(self, mz: float) -> float | None:
        """A line's full width at half maximum at ``mz``, or None if unknown."""
        if self._resolution is None:
            return None
        try:
            resolving_power = float(self._resolution(float(mz)))
        except (TypeError, ValueError, ZeroDivisionError, ArithmeticError):
            return None
        if not math.isfinite(resolving_power) or resolving_power <= 0:
            return None
        return 1e6 / resolving_power

    def of(self, peak_id) -> LineQuality:
        """How well the peak with this id can place its line."""
        key = str(peak_id)
        quality = self._read.get(key)
        if quality is None:
            position = self._position.get(key)
            if position is None:
                quality = UNREAD_LINE
            else:
                snr = None if self._snr is None else float(self._snr[position])
                quality = LineQuality(
                    snr=snr if snr is not None and math.isfinite(snr) else None,
                    push_ppm=self._push_ppm(position),
                )
            self._read[key] = quality
        return quality

    def holds(self, peak_id) -> bool:
        """Whether the peak with this id is one of the sample's."""
        return str(peak_id) in self._position

    def span(self) -> tuple[float, float] | None:
        """The m/z the spectrum measured, or None where nothing says.

        The sample's recorded range, widened to any peak beyond it: a peak is
        a reading of its m/z, and a scan range is the one the method asked
        for, on the axis the instrument recorded, which the file's m/z
        calibration moves its peaks off by parts per million. Where the sample
        records no range, its lightest and its heaviest peak, the only ends
        its peak list can give: a list that leaves out weak and satellite
        peaks can end far inside what was measured.
        """
        ends = [] if self._mz_range is None else [self._mz_range]
        if self._mz.size:
            ends.append((float(self._mz[0]), float(self._mz[-1])))
        if not ends:
            return None
        return min(low for low, _ in ends), max(high for _, high in ends)

    def between(self, low: float, high: float) -> list[tuple[str, float]]:
        """The peaks whose m/z lies in ``[low, high]``, by m/z.

        :param low: The window's lower end.
        :param high: Its upper end.
        :return: Each peak's id and intensity.
        """
        start = int(np.searchsorted(self._mz, low, side="left"))
        stop = int(np.searchsorted(self._mz, high, side="right"))
        return [
            (self._ids[at], float(self._intensity[at])) for at in range(start, stop)
        ]

    def peak(self, peak_id) -> tuple[float, float] | None:
        """The m/z and intensity of the peak with this id, or None if not one."""
        position = self._position.get(str(peak_id))
        if position is None:
            return None
        return float(self._mz[position]), float(self._intensity[position])

    def line_reading(
        self,
        peak_id: str,
        line_mz: float,
        share: float,
        own_intensity: float,
        tolerance_ppm: float,
    ) -> dict:
        """What a peak reads as a predicted line of another peak's ion.

        :param peak_id: A peak the spectrum holds.
        :param line_mz: The line's predicted m/z.
        :param share: Its predicted share of the main line.
        :param own_intensity: The main line's intensity.
        :param tolerance_ppm: The run's match window.
        :return: The peak's mass error from the line and, where the main line
            has an intensity, its observed share of that one and the share's
            error relative to the predicted one. Where the run's matcher
            (``line_model.nearest_peaks``) takes another peak for the line,
            the nearest one in its window, that one's id too, as
            ``nearest_peak_id``.
        """
        mz, intensity = self.peak(peak_id)
        reading: dict = {"mz_error_ppm": round((mz - line_mz) / line_mz * 1e6, 4)}
        found, index = nearest_peaks(self._mz, np.array([line_mz]), tolerance_ppm)
        if found[0] and self._ids[index[0]] != str(peak_id):
            reading["nearest_peak_id"] = self._ids[index[0]]
        if own_intensity > 0:
            observed = round(intensity / own_intensity, 6)
            reading["observed_share"] = observed
            if share > 0:
                reading["abundance_error"] = round(observed / share - 1, 6)
        return reading

    def around(self, mz: float, reach: float) -> list[tuple[str, float, float]]:
        """The peaks within ``reach`` of ``mz``, both ends included, by m/z.

        :param mz: The middle of the window.
        :param reach: Its half-width, in m/z.
        :return: Each peak's id, m/z and intensity.
        """
        start = int(np.searchsorted(self._mz, mz - reach, side="left"))
        stop = int(np.searchsorted(self._mz, mz + reach, side="right"))
        return [
            (self._ids[at], float(self._mz[at]), float(self._intensity[at]))
            for at in range(start, stop)
        ]

    def intensity_span(self) -> tuple[float, float] | None:
        """The least positive and the greatest intensity, or None for none."""
        positive = self._intensity[self._intensity > 0]
        if not positive.size:
            return None
        return float(positive.min()), float(positive.max())

    def _push_ppm(self, position: int) -> float:
        mz = float(self._mz[position])
        fwhm = self.fwhm_ppm(mz)
        if fwhm is None:
            return 0.0
        reach = mz * fwhm * 1e-6 * OVERLAP_REACH_FWHM
        low = int(np.searchsorted(self._mz, mz - reach, side="left"))
        high = int(np.searchsorted(self._mz, mz + reach, side="right"))
        others = np.delete(self._intensity[low:high], position - low)
        tallest = float(others.max()) if others.size else 0.0
        if tallest <= 0:
            return 0.0
        own = float(self._intensity[position])
        return OVERLAP_PUSH_FWHM * fwhm * (1.0 if own <= 0 else min(1.0, tallest / own))

    def snapshot(self) -> dict:
        """What the run had to read its lines with, for its record."""
        return {
            "noise": self._snr is not None and bool(np.isfinite(self._snr).any()),
            "resolution": self._resolution is not None,
            # Whether the ends of the spectrum were the sample's recorded m/z
            # range, or its peak list's first and last peaks (``span``).
            "mz_range": self._mz_range is not None,
            "precision_snr": PRECISION_SNR,
            "overlap_reach_fwhm": OVERLAP_REACH_FWHM,
            "overlap_push_fwhm": OVERLAP_PUSH_FWHM,
        }


def line_tolerance_ppm(
    precision_ppm: float,
    child: LineQuality = UNREAD_LINE,
    parent: LineQuality = UNREAD_LINE,
) -> float:
    """How far two lines of one ion can miss each other on their own quality.

    The class's bar (:func:`tracking_tolerance_ppm`) widened by what each line
    can deliver: its noise in quadrature, as the bar's own width is, and each
    neighbour's push on top, since a push is a shift rather than a scatter.
    Equal to the class's bar for two lines the class's precision describes.

    :param precision_ppm: The instrument class's precision.
    :param child: The isotopologue's line.
    :param parent: Its parent's.
    :return: The widest miss the two lines' own quality explains.
    """
    noise = math.sqrt((child.noise_ratio + parent.noise_ratio) / 2.0)
    return (
        tracking_tolerance_ppm(precision_ppm) * noise + child.push_ppm + parent.push_ppm
    )


def tracking_of(
    child_error_ppm: float | None,
    parent_error_ppm: float | None,
    *,
    precision_ppm: float,
    child: LineQuality = UNREAD_LINE,
    parent: LineQuality = UNREAD_LINE,
) -> str:
    """How an isotopologue's mass error follows its parent's.

    :param child_error_ppm: The isotopologue's own mass error.
    :param parent_error_ppm: Its parent's.
    :param precision_ppm: The instrument class's precision.
    :param child: How well the isotopologue's peak places its line.
    :param parent: How well its parent's does.
    :return: :data:`TRACKING_TRACKS`, :data:`TRACKING_IN_DOUBT` or
        :data:`TRACKING_UNTRACKED`.
    """
    if child_error_ppm is None or parent_error_ppm is None:
        return TRACKING_UNTRACKED
    child_error, parent_error = float(child_error_ppm), float(parent_error_ppm)
    if not (math.isfinite(child_error) and math.isfinite(parent_error)):
        return TRACKING_UNTRACKED
    if tracks(child_error, parent_error, precision_ppm):
        return TRACKING_TRACKS
    miss = abs(child_error - parent_error)
    if miss <= line_tolerance_ppm(precision_ppm, child, parent):
        return TRACKING_IN_DOUBT
    return TRACKING_UNTRACKED


def isotopologue_tracking(
    assignments: list[dict],
    *,
    precision_ppm: float,
    lines: SpectrumLines | None = None,
) -> dict[str, str]:
    """How every committed isotopologue with an owner follows it.

    :param assignments: Every row built for this sample.
    :param precision_ppm: The instrument class's precision.
    :param lines: The sample's peaks, read for their quality; without them
        every line is one the class's precision describes.
    :return: :func:`tracking_of`'s answer keyed by ``peak_assignment_id``.
    """
    by_id = {
        str(row["peak_assignment_id"]): row
        for row in assignments
        if row.get("peak_assignment_id")
    }
    tracking: dict[str, str] = {}
    for row in assignments:
        owner_id = row.get("owner_peak_assignment_id")
        if not is_committed(row) or row.get("role") != ROLE_ISO_CHILD or not owner_id:
            continue
        owner = by_id.get(str(owner_id)) or {}
        tracking[str(row["peak_assignment_id"])] = tracking_of(
            row.get("mz_error_ppm"),
            owner.get("mz_error_ppm"),
            precision_ppm=precision_ppm,
            child=UNREAD_LINE if lines is None else lines.of(row.get("sample_peak_id")),
            parent=(
                UNREAD_LINE
                if lines is None or not owner
                else lines.of(owner.get("sample_peak_id"))
            ),
        )
    return tracking


def corroboration_of(
    assignments: list[dict],
    *,
    precision_ppm: float,
) -> dict[str, str | None]:
    """Per committed row: what this run has for it beyond the mass fit.

    Two answers. The first anchors the run's calibration and exempts the row
    from the gate's cap:

    - :data:`CORROBORATED_ISOTOPOLOGUE` - the reading committed a monoisotopic
      peak and at least one isotopologue of the same ion WHOSE MASS ERROR
      TRACKS ITS PARENT'S, so the spectrum agrees in a second place rather than
      in a place the matching window happened to reach. Both rows of such a
      pair are corroborated by it; a child that does not track corroborates
      nothing, including itself. Nor does a line a claim read as the ion's
      (:mod:`envelope_claims`), even where it tracks: the run committed it as
      something else first, which is the doubt the claim records.
    - ``None`` - the row rests on the mass fit alone. A Stage A row that no
      isotopologue tracks is one of these, the target library's as a reference
      mirror's: a list's word is no corroboration here (MAS-1250).

    :param assignments: Every row built for this sample, in any order.
    :param precision_ppm: The instrument class's precision. The bar a child's
        error must meet against its parent's is ``line_model.TRACKING_WIDTHS``
        of it, which is a three sigma test on their difference.
    :return: Corroboration keyed by ``peak_assignment_id``, committed rows only.
    """
    error_by_id = {
        str(row["peak_assignment_id"]): row.get("mz_error_ppm")
        for row in assignments
        if row.get("peak_assignment_id")
    }
    # The children that are their parents' isotopologues, and the parents they
    # confirm. Resolved first, because a row's own corroboration depends on the
    # whole envelope rather than on the row.
    tracking_children: set[str] = set()
    confirmed_owners: set[str] = set()
    for row in assignments:
        owner_id = row.get("owner_peak_assignment_id")
        if not is_committed(row) or not owner_id or is_claimed(row):
            continue
        if tracks(
            row.get("mz_error_ppm"), error_by_id.get(str(owner_id)), precision_ppm
        ):
            tracking_children.add(str(row["peak_assignment_id"]))
            confirmed_owners.add(str(owner_id))

    corroboration: dict[str, str | None] = {}
    for row in assignments:
        if not is_committed(row):
            continue
        row_id = str(row["peak_assignment_id"])
        if row_id in tracking_children or row_id in confirmed_owners:
            corroboration[row_id] = CORROBORATED_ISOTOPOLOGUE
        else:
            corroboration[row_id] = None
    return corroboration


@dataclass(frozen=True)
class SourceLineCap:
    """The m/z calibration node's cap on a calibrant's brightness, as the
    mass gate reads the source's own lines by it.

    A source's brightest lines read above the weaker lines of its own ladder
    on the gate's Orbitrap sets, and above the trend of the file's analytes:
    the calibration node leaves such a line out of its fit
    (``calibration_config.ORBI_CALIBRANT_TIC_SHARE_MAX`` has the
    measurement), and this leaves it out of the gate's anchors, by the same
    cap (``config.calibrants_over_cap``). A line's share is its height
    averaged over the sample's scans, as the engine reads every peak
    (``sample_inputs.load_sample_peaks``), against their mean ion current per scan,
    as the node reads a file's calibrants.

    A sample stitched from several scan streams averages each line over its
    own stream's scans, and each of those scans fills the trap with that
    stream's ions alone: its share is of that stream's mean ion current
    (``tic_by_peak``), as the node fits each stream on its own calibrants.
    Against the polarity's, pooled over every stream's scans, a reagent line
    read as several times its share, and a line of a narrow window as a
    fraction of its own.

    :param tic: The sample's mean total ion current per scan, its polarity's;
        what a line of no stream in ``tic_by_peak`` is held to.
    :param tic_share_max: The largest share of it one line may carry, or None.
    :param peak_intensity_max: The largest intensity one line may have, or
        None.
    :param tic_by_peak: For a stitched sample, the mean ion current per scan
        of the stream each peak is of, by ``sample_peak_id``; None otherwise.
    """

    tic: float
    tic_share_max: float | None = None
    peak_intensity_max: float | None = None
    tic_by_peak: Mapping[str, float] | None = field(default=None, hash=False)

    def tic_of(self, row: dict) -> float:
        """The ion current a source line's share is of."""
        if self.tic_by_peak is None:
            return self.tic
        return self.tic_by_peak.get(str(row.get("sample_peak_id")), self.tic)

    def over(self, row: dict) -> bool:
        """Whether a source line is brighter than the cap; one whose
        intensity is not recorded is not."""
        intensity = row.get("sample_peak_intensity")
        if intensity is None:
            return False
        intensity = float(intensity)
        tic = self.tic_of(row)
        share = intensity / tic if tic > 0 else math.nan
        return bool(
            calibrants_over_cap(
                [intensity], [share], self.tic_share_max, self.peak_intensity_max
            )[0]
        )


def _monoisotopic_source_lines(reagent_lines: Sequence[dict]) -> list[dict]:
    """The rows of the source's monoisotopic lines that carry a finite error."""
    lines = []
    for row in reagent_lines:
        if row.get("role") != ROLE_REAGENT or row.get("isotope_label") is not None:
            continue
        error = row.get("mz_error_ppm")
        if error is not None and math.isfinite(float(error)):
            lines.append(row)
    return lines


def reagent_line_errors(
    reagent_lines: Sequence[dict], cap: SourceLineCap | None = None
) -> list[float]:
    """The mass errors of the source's own monoisotopic lines, as anchors.

    A line the reagent pre-pass claimed is the best-known mass in the file: its
    ion's composition is the source's, so its mass error measures the axis and
    nothing else. Every family the pre-pass claims counts - the reagent's
    ladder, the air's ions and the calibrant beam - because on a
    charge-transfer source the air's ions are the mode's calibration compounds:
    on the wide-window cylinder set N3+ and NO2+ were the gate's brightest
    anchors until the pre-pass claimed them as the source's, and four of its
    seven files then had too few anchors left to fit a centre.

    Monoisotopic lines only, for the reason a committed isotopologue does not
    anchor the fit (:func:`fit_run_mass_accuracy`): it is the same ion measured
    on a weaker peak. And none brighter than the calibrant cap, which reads
    high (:class:`SourceLineCap`).

    :param reagent_lines: The rows the reagent pre-pass built
        (``reagent_pass.build_reagent_assignments``). A row of another role is
        ignored.
    :param cap: The calibrant cap, or None for none.
    :return: The mass error of each monoisotopic line, in ppm, non-finite ones
        and the ones over the cap left out.
    """
    return [
        float(row["mz_error_ppm"]) for row in anchoring_source_lines(reagent_lines, cap)
    ]


def anchoring_source_lines(
    reagent_lines: Sequence[dict], cap: SourceLineCap | None = None
) -> list[dict]:
    """The rows of the source's lines that anchor the refit
    (:func:`reagent_line_errors`): monoisotopic, a finite error, and none
    brighter than the calibrant cap."""
    return [
        row
        for row in _monoisotopic_source_lines(reagent_lines)
        if cap is None or not cap.over(row)
    ]


def capped_source_lines(
    reagent_lines: Sequence[dict], cap: SourceLineCap | None = None
) -> int:
    """How many of the source's monoisotopic lines the cap leaves out of the
    anchors (:func:`reagent_line_errors`)."""
    if cap is None:
        return 0
    return sum(1 for row in _monoisotopic_source_lines(reagent_lines) if cap.over(row))


def fit_run_mass_accuracy(
    assignments: list[dict],
    corroboration: dict[str, str | None],
    reagent_lines: Sequence[dict] = (),
    source_line_cap: SourceLineCap | None = None,
) -> MassCalibration:
    """Fit the run's mass accuracy over the rows it corroborated.

    The same robust fit the rest of the engine measures a sample with
    (``fit_mass_accuracy``: median and scaled MAD), over a different and much
    larger set of anchors. Stage A's fit is over the target library's matched
    isotopologues, which on a sample whose library holds two targets is nothing;
    this is over everything the run committed and had a second reason for, which
    on the same sample is hundreds of rows. That is what makes the calibration
    the run's own rather than the library's. A Stage A row, of the target
    library or a reference mirror, anchors it only when an isotopologue tracks
    it: a list's word is not a second reason (:func:`corroboration_of`).

    The source's own monoisotopic lines anchor it beside the commits
    (:func:`reagent_line_errors`), pooled with them. The reagent-line offset
    reads the same pre-pass where a target library is too thin
    (``mass_accuracy.reagent_line_offset``), but only the reagent's ladder and the
    calibrant beam, isotope lines included: it leaves out the air's ions, which
    sit where the axis bends. Here every family is wanted, monoisotopic lines
    only: on a charge-transfer source the air's ions are the mode's calibration
    compounds. On a sample with hundreds of corroborated commits a handful of
    lines moves neither number; on one whose source's ions are its calibration
    compounds they are what makes a fit possible at all. They can sit off the
    analytes' axis: a source's brightest lines read above the weaker lines of
    their own ladder on the gate's Orbitrap sets, so a line brighter than the
    calibration node's cap on its calibrants is left out here as there
    (:class:`SourceLineCap`). On the wide-window cylinder set that is N3+, at
    about 80 % of the ion current and 3 ppm above the analytes' trend, one of
    the 8 or 9 source lines among 15 to 27 anchors.

    Only corroborated rows anchor it, and that is the point rather than a
    limitation: fitting over every commit would measure the spread of the rows
    being judged, so the distribution would widen to accommodate whatever sits
    in its tail and the gate would be unable to find anything by construction.
    An anchor is still judged against the fit it is part of, which a median and
    a scaled MAD allow: a line off calibration is one anchor among the run's
    corroborated commits, and it moves neither.

    Monoisotopic rows only. An isotopologue is the same ion measured on a weaker
    peak, so it is the wider row wherever it is real - 0.35 ppm against 0.12 for
    the M0 rows it belongs to on the sparse Orbitrap set - and where it is not
    real it is a coincidence of the matching window. Letting isotopologues anchor
    made the recorded calibration theirs on every TOF set: on the bromide TOF
    set they and the M0 rows they "confirmed" were two thirds of the anchors and
    put the run at +0.4 to +1.6 ppm and 4.4 to 4.6 ppm wide, while the run's own
    uncorroborated M0 rows sat at -0.1 to +0.1 and 2.7 to 2.9 wide.

    Where that fit is measured, the centre may follow the mass range, and that
    line is fitted over every committed monoisotopic row rather than over the
    anchors (``fit_mass_trend``, whose acceptance rule is peaky's). The anchors
    thin out exactly where the shape lives, because a small ion's isotopologue
    is too weak to track: on the sparse Orbitrap set three or four of about
    forty anchors sit below m/z 104, where 27 to 29 commits sit at -1.1 to -1.3
    ppm, and the rule's lever guard - five points in each half of the fitted
    range - refuses the anchors' line on every sample. Over the commits the
    line is accepted on all six at -0.11 to -0.14 mDa, which is where the
    anchors' own line sits once that guard is relaxed. What keeps the rows
    being judged out of the WIDTH does not carry to this line: a width fitted
    over them stretches to cover their tail, while a line of two parameters
    trimmed at three widths is not bent by one, and the rule refuses a line the
    commits do not demand. That rule is also what keeps a trend off the
    long-range Orbitrap set, whose anchors alone accept a 1/mz line through
    their dip to -0.9 ppm at m/z 300-450, which about 140 commits above m/z
    450, sitting near 0 ppm, contradict. The source's lines are not among those
    commits: the line describes the rows the gate judges, and the source's lines
    are none of them.

    :param assignments: Every row built for this sample.
    :param corroboration: What :func:`corroboration_of` answered for them.
    :param reagent_lines: The rows the reagent pre-pass built, read and never
        modified; empty for a run with no pre-pass.
    :param source_line_cap: The calibrant cap the source's lines are read by,
        or None for none.
    :return: The offset and width, each None where too few anchors were found,
        and where both were found, the trend or the rule that refused it.
    """
    errors = [
        row["mz_error_ppm"]
        for row in assignments
        if row.get("role") == ROLE_M0
        and corroboration.get(str(row.get("peak_assignment_id"))) is not None
        and row.get("mz_error_ppm") is not None
    ]
    source_errors = reagent_line_errors(reagent_lines, source_line_cap)
    mu, sigma = fit_mass_accuracy(errors + source_errors)
    calibration = MassCalibration(
        mu_ppm=mu,
        sigma_ppm=sigma,
        anchors=len(errors) + len(source_errors),
        reagent_anchors=len(source_errors),
        reagent_capped=capped_source_lines(reagent_lines, source_line_cap),
    )
    if not calibration.measured:
        return calibration
    commits = [
        (peak_mz(row), row["mz_error_ppm"])
        for row in assignments
        if row.get("role") == ROLE_M0
        and str(row.get("peak_assignment_id")) in corroboration
        and row.get("mz_error_ppm") is not None
        and peak_mz(row) is not None
    ]
    trend, refused = fit_mass_trend(
        [mz for mz, _ in commits], [error for _, error in commits]
    )
    return replace(
        calibration, trend=trend, trend_refused=refused, trend_rows=len(commits)
    )


def apply_mass_gate(
    assignments: list[dict],
    *,
    model: MeasurementModel,
    fallback_sigma_ppm: float,
    lines: SpectrumLines | None = None,
    reagent_lines: Sequence[dict] = (),
    source_line_cap: SourceLineCap | None = None,
    refit: bool = True,
    rescore: Callable[[MeasurementModel], int] | None = None,
) -> tuple[dict, MeasurementModel]:
    """Record every commit's ``mass_z`` and cap the outliers no envelope confirms.

    :func:`measure_mass_gate` and then :func:`cap_mass_gate`, for a ledger no
    pass changes the readings of in between. The parameters are
    :func:`measure_mass_gate`'s.

    :return: A JSON-serializable summary for the run's config, and the model
        the rows were judged at.
    """
    summary, judged_at = measure_mass_gate(
        assignments,
        model=model,
        fallback_sigma_ppm=fallback_sigma_ppm,
        lines=lines,
        reagent_lines=reagent_lines,
        source_line_cap=source_line_cap,
        refit=refit,
        rescore=rescore,
    )
    return cap_mass_gate(assignments, summary), judged_at


def committed_mz(
    assignments: Sequence[dict], corroboration: Mapping[str, str | None]
) -> list[float]:
    """The m/z of every committed monoisotopic row, over which a refitted
    model's centre is compared with the one the rows were scored at."""
    return [
        mz
        for row in assignments
        if row.get("role") == ROLE_M0
        and str(row.get("peak_assignment_id")) in corroboration
        and (mz := peak_mz(row)) is not None
    ]


def measure_mass_gate(
    assignments: list[dict],
    *,
    model: MeasurementModel,
    fallback_sigma_ppm: float,
    lines: SpectrumLines | None = None,
    reagent_lines: Sequence[dict] = (),
    source_line_cap: SourceLineCap | None = None,
    refit: bool = True,
    rescore: Callable[[MeasurementModel], int] | None = None,
) -> tuple[dict, MeasurementModel]:
    """Refit the run's measurement model on its corroborated commits (v2),
    and record every commit's ``mass_z`` and the strongest tier it may hold on
    it, lowering none (:func:`cap_mass_gate`).

    Modifies the rows' provenance in place, and runs after both stages and both
    pre-passes have built them: the corroboration it reads is a property of the
    whole ledger (which M0 kept an isotopologue, which peak Stage A claimed), so
    no stage can answer it alone.

    It reads no tier, and no formula beyond whether a row commits one: the
    rows' mass errors, which rows are whose isotopologues and which a claim
    read as a line. So a pass that only changes which molecule a row's ion is
    read as (the partner gate) changes nothing it measured, and can run after
    it and read its ceilings, before any cap is applied.

    The rows are judged at the model they were scored at. Where the refit
    moves the centre or the width beyond the bound
    (``measurement_model.refit_adopts``), or the model the rows were scored
    at was no measurement of the sample's own and the refit is, the run takes
    v2: ``rescore`` scores every row again at it before any distance is read,
    so a row's fit score and its ``mass_z`` are read at one centre and one
    width. Otherwise the model stands, and a run whose commits are too few for
    v2 is judged at v1.

    Nothing is capped for its distance where the model judged at is not the
    sample's own (``MeasurementModel.measured``): a sample with too few
    anchors to fit a centre and a width has not earned the right to demote
    anything on it, and standing down is recorded rather than being
    indistinguishable from a run that found nothing to demote. An isotopologue
    that does not track its parent is held at ``candidate`` either way, since
    that compares two of the run's own lines and needs no calibration.

    Every judged row's record names the strongest tier it may hold here
    (``ceiling``) and why; :func:`cap_mass_gate` lowers the row to it and
    records that it did (``capped``). A pass that reads another row's tier as
    a bar reads it under this ceiling (``engine.tier_under_ceiling``), so the
    bar holds whether or not the cap has run yet.

    :param assignments: Every row built for this sample, modified in place.
    :param model: The measurement model the rows were scored at: the run's v1,
        or for a path that fits none of its own a decoy's control's or the
        sample's recorded one.
    :param fallback_sigma_ppm: The instrument class's width, the precision an
        isotopologue has to track its parent within
        (``profiles.resolve_fallback_sigma_ppm``).
    :param lines: The sample's peaks, read for how well each places its line.
        Without them every line is one the class's precision describes, so no
        isotopologue is in doubt: it tracks or it does not.
    :param reagent_lines: The rows the reagent pre-pass built, whose
        monoisotopic lines anchor the refit beside the corroborated commits
        (:func:`fit_run_mass_accuracy`). Read only: a reagent row is no
        commit, so it is neither judged nor modified.
    :param source_line_cap: The calibrant cap those lines are read by
        (:class:`SourceLineCap`), or None for none.
    :param refit: Whether the model is refitted on the commits. A decoy's
        commits are wrong formulas on a moved axis, and fitted over them the
        model would centre on the shift: a decoy is judged at its control's,
        and a path that reads the sample's recorded model at that one.
    :param rescore: Scores every row again at a model the refit adopts, in
        place, and answers how many it scored; None scores none.
    :return: A JSON-serializable summary for the run's record, whose counts of
        capped rows :func:`cap_mass_gate` fills in; and the model the rows
        were judged at.
    """
    corroboration = corroboration_of(assignments, precision_ppm=fallback_sigma_ppm)
    tracking = isotopologue_tracking(
        assignments, precision_ppm=fallback_sigma_ppm, lines=lines
    )
    judged_at = model
    refit_record: dict | None = None
    if refit:
        v2 = fit_run_mass_accuracy(
            assignments, corroboration, reagent_lines, source_line_cap
        ).as_model(model)
        adopted, refit_record = refit_adopts(
            model, v2, committed_mz(assignments, corroboration)
        )
        # What the refit measured, adopted or not, so a run that stayed at v1
        # shows how close v2 came.
        refit_record["anchors"] = dict(v2.anchors)
        if v2.measured and not adopted:
            refit_record["model"] = v2.record()
        if adopted:
            judged_at = v2
            refit_record["rescored"] = 0 if rescore is None else int(rescore(v2))
    summary = {
        "cap_z": OFF_CALIBRATION_Z,
        "floor_z": BELOW_ASSIGNABILITY_Z,
        "precision_ppm": float(fallback_sigma_ppm),
        "applied": judged_at.measured,
        "committed": len(corroboration),
        "corroborated": sum(1 for value in corroboration.values() if value),
        # Rows capped for their distance from the centre.
        "capped": 0,
        "below_assignability": 0,
        # How the committed isotopologues follow their parents, what the run
        # read their lines with, and the ones held at candidate for it alone.
        "isotopologues": {
            outcome: sum(1 for value in tracking.values() if value == outcome)
            for outcome in (TRACKING_TRACKS, TRACKING_IN_DOUBT, TRACKING_UNTRACKED)
        },
        "lines": (lines or SpectrumLines([], [], [])).snapshot(),
        "capped_in_doubt": 0,
        "capped_untracked": 0,
    }
    if refit_record is not None:
        summary["refit"] = refit_record
    else:
        # Said only where it holds, so a run that refitted records what it
        # always has.
        summary["inherited"] = True

    for row in assignments:
        row_id = str(row.get("peak_assignment_id"))
        if row_id not in corroboration:
            continue
        corroborated = corroboration[row_id]
        gate: dict = {"corroborated_by": corroborated}
        followed = tracking.get(row_id)
        if followed is not None:
            gate["tracking"] = followed
        z = judged_at.z_of(row.get("mz_error_ppm"), peak_mz(row))
        provenance = row.setdefault("provenance", {})
        if z is not None:
            provenance["mass_z"] = round(z, 2)
        ceiling, reason = _cap_of(corroborated, followed, z)
        if ceiling is not None:
            # The strongest tier the row may hold here, and why, recorded
            # whether or not the cap is what lowers the row to it.
            gate["ceiling"] = ceiling
            gate["reason"] = reason
        provenance["mass_gate"] = gate
    return summary, judged_at


def cap_mass_gate(assignments: list[dict], summary: dict | None = None) -> dict:
    """Hold every judged row under the ceiling :func:`measure_mass_gate`
    recorded for it, in place.

    Only ever downwards. A row the bands already put below its ceiling is not
    lifted onto it, and the gate's word for such a row is its ceiling alone: it
    did not decide that tier and must not appear to have. A row it lowers
    records that it did (``capped``). It reads nothing but each row's own
    record, so it gives a row the same tier before or after the other caps.

    :param assignments: The rows :func:`measure_mass_gate` judged, modified in
        place.
    :param summary: Its summary, whose counts of capped rows this fills in;
        None counts nothing.
    :return: The summary.
    """
    summary = summary if summary is not None else {}
    for row in assignments:
        gate = (row.get("provenance") or {}).get("mass_gate")
        if not isinstance(gate, dict):
            continue
        ceiling = gate.get("ceiling")
        if ceiling not in TIER_RANK or TIER_RANK[row["tier"]] <= TIER_RANK[ceiling]:
            continue
        row["tier"] = ceiling
        gate["capped"] = ceiling
        reason = gate.get("reason")
        if reason == REASON_OFF_CALIBRATION:
            _count(summary, "capped")
            _count(summary, "below_assignability", ceiling == TIER_BELOW_ASSIGNABILITY)
        elif reason == REASON_ISOTOPOLOGUE_IN_DOUBT:
            _count(summary, "capped_in_doubt")
        else:
            _count(summary, "capped_untracked")
    return summary


def _count(summary: dict, key: str, by: bool = True) -> None:
    summary[key] = summary.get(key, 0) + int(by)


def _cap_of(
    corroborated: str | None, followed: str | None, z: float | None
) -> tuple[str | None, str | None]:
    """The strongest tier a commit may hold here, and the reason it is held.

    :param corroborated: What :func:`corroboration_of` answered for the row.
    :param followed: How it follows its parent, for an isotopologue.
    :param z: Its distance from the run's centre, where one was measured.
    """
    if corroborated == CORROBORATED_ISOTOPOLOGUE or followed == TRACKING_TRACKS:
        # A pair of lines that measure one axis. A line that tracks and still
        # corroborates nothing is one a claim read as the ion's, and its claim
        # already holds it at candidate.
        return None, None
    if followed == TRACKING_IN_DOUBT:
        # Its distance from the centre is no more telling than its distance from
        # its parent, which its own line explains.
        return TIER_CANDIDATE, REASON_ISOTOPOLOGUE_IN_DOUBT
    distance = None if z is None else _cap_for(abs(z))
    if distance is not None:
        return distance, REASON_OFF_CALIBRATION
    if followed == TRACKING_UNTRACKED:
        return TIER_CANDIDATE, REASON_ISOTOPOLOGUE_UNTRACKED
    return None, None


def _cap_for(abs_z: float) -> str | None:
    """The strongest tier a row this far off the run's centre may hold."""
    if abs_z > BELOW_ASSIGNABILITY_Z:
        return TIER_BELOW_ASSIGNABILITY
    if abs_z > OFF_CALIBRATION_Z:
        return TIER_CANDIDATE
    return None
