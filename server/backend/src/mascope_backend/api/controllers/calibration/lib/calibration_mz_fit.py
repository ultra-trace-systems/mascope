"""
Functionalities related to the m/z fitting calibration processes.

General calibration workflow:
- Load calibration compounds from the selected target collection and fetch their
   isotopes for the requested ionization mechanisms and instrument resolution.
- Load detected peaks from the sample file and filter candidate peaks by polarity,
   signal-to-noise ratio, proximity to target m/z values, and instrument
   resolution to remove overlapping peaks. On a TOF, overlapping peaks that
   are the parts of one calibrant line are read as that line instead
   (``tof_line_parts``).
- Load peak time series for the remaining candidates, reduce them to scan
   timestamps, and extract instrument-specific peak intensities.
- Match each target isotope to the most intense sample peak within the refine
   window and calculate match statistics. A TOF file's calibrants are found
   by a consensus in TOF space instead: the axis on which the most calibrant
   ions find a peak, wherever the file's own axis puts them
   (``tof_calibrant_search``).
- Keep only calibration candidates that satisfy abundance, intensity, m/z error,
   and match-score thresholds.
- Leave out the calibrants brighter than the cap, by their share of the ion
   current or their intensity: the brightest lines read high on the
   Orbitrap. A cap that would leave too few for a fit is set aside.
- Fit an instrument-specific calibration model:
   - TOF: multi-point fit using tof and m/z pairs.
   - Orbitrap: one-point scaling based on observed-to-target m/z ratios.
- Refine the calibration set by removing peaks with unacceptable residual errors;
   for small match sets, evaluate all subsets to find the most self-consistent fit.
- For a TOF fit on four calibrant ions or more, fit Tofwerk's three-parameter
   mode 2 to the same calibrants as well and record each model's error at
   each ion, fitted on the others; the fit stays mode 0.
- Build calibration statistics, summary metrics, and warnings when calibration is
   missing, underdetermined, or inaccurate.
- For a TOF fit, say what it was made on: every candidate point with its
   residual, the m/z span of the points kept, the version of the calibration
   collection, the model and the node's version, and how far the file's
   strong peaks reach.
- For an Orbitrap fit, report the offset in mDa its calibrants carry beside
   the factor, fitted and not applied (:func:`offset_report`).
- Apply the accepted calibration by updating stored calibration parameters and
   rewriting relevant m/z coordinates in the sample file.

A raw Orbitrap file whose peaks are detected per scan stream and stitched
(``mascope_signal.stitch``) is calibrated stream by stream: its record carries
a factor for each stream beside the file's (``mascope_signal.mz_factor``), and
an apply moves each stream's peaks and signals by that stream's own. Its fit
is one fit per stream of the sample's polarity, each on the calibrants that
stream itself holds; a stream that holds none takes a neighbour's factor,
shifted by what the two read in their overlap where they share enough ions
and as it is where they do not (``mascope_signal.mz_factor.carry_across``).
"""

import asyncio
import hashlib
import json
import math
from abc import abstractmethod
from itertools import combinations
from typing import Callable, Iterable

import numpy as np
import pandas as pd

import mascope_file.io as m_io
import mascope_file.name as m_name
import mascope_signal.compute as m_compute
import mascope_signal.mz_factor as m_factor
import mascope_signal.stitch as m_stitch
from mascope_backend.api.controllers.calibration.lib import (
    calibrant_neighbours,
    tof_calibrant_search,
    tof_line_parts,
)
from mascope_backend.api.controllers.samples.lib.samples_segments import (
    segment_label,
)
from mascope_backend.api.controllers.target.associations.target_compound_in_target_collection_controller import (
    get_target_compound_in_target_collection,
)
from mascope_backend.api.controllers.target.ions.target_ions_controller import (
    get_target_ions,
)
from mascope_backend.api.controllers.target.isotopes.target_isotopes_controller import (
    get_target_isotopes,
)
from mascope_backend.api.lib.api_features import (
    api_controller,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
    MzCalibrationParams,
    OrbiCalibrationParams,
    TofCalibrationParams,
)
from mascope_backend.api.models.calibration.config import calibration_config
from mascope_backend.api.new.instrument_configs.lib import (
    read_instrument_functions,
)
from mascope_backend.runtime import runtime
from mascope_backend.socket.notifications import (
    UserNotification,
    send_progress_user_notification,
)
from mascope_match.compute.isotopes import (
    calculate_match_stats,
)
from mascope_match.params import (
    UnmatchedIsotopeParams,
)
from mascope_signal.peak import DEFAULT_SAMPLE_INTERVAL_NS, rows_set_apart
from mascope_thermo.scan_filter import parse_stream_key
from mascope_tofwerk.calibration import FITTED_MODES, mz_calibrate, tof_to_mass


#: The fewest calibrants a TOF fit is made on, by the Tofwerk mode it fits:
#: one more than the model has parameters. A model passes through as many
#: points as it has parameters, whatever they are, so its residuals there are
#: zero by construction, and the residual rule and the exact subset search,
#: which keep the calibrants that agree with each other best, would always
#: keep such a set: three points under mode 2, two under mode 0.
TOF_MINIMUM_CALIBRATION_POINTS = {
    mode: n_parameters + 1 for mode, n_parameters in FITTED_MODES.items()
}
ORBI_MINIMUM_CALIBRATION_POINTS = 1
LARGE_SAMPLE_SIZE_THRESHOLD = 5

#: The version of the TOF calibration node: how it matches calibrants, which
#: it keeps and how it fits them. Stored with every TOF fit
#: (``quality.node_version``), so a file one version fitted can be told from
#: a file another did, and a change to any of the three is a new version.
#: Version 1 fitted mode 0 alone; version 2 fits mode 2 beside it and keeps
#: the one that predicts the calibrants better, by their held-out error
#: (MAS-181); version 3 finds the calibrants on the axis most of them agree
#: on rather than within the refine window of the file's own axis
#: (``tof_calibrant_search``). Version 4 changes two things, which no
#: release carried apart:
#:
#: - It ranks those axes first by the ions they hold a candidate of that no
#:   other line of the ion contradicts (``tof_calibrant_search.contradicted``),
#:   and takes an axis of the wider search window only when it holds more
#:   such ions (:meth:`TofCalibrationHandler._match_isotopes`), so faint peaks
#:   taken for Br2- and Br3- no longer outnumber Br- and BrH2O- (MAS-1810). A
#:   search in which no candidate is contradicted, as on a set of single-line
#:   ions, is version 3's.
#: - It keeps mode 0 for every file again (MAS-1805). Versions 2 and 3 chose
#:   mode 2 file by file, on calibrants that end at 188 to 240 Th on most
#:   negative-ion TOFs, and the choice decided the axis far above them: on
#:   one instrument, files minutes apart took different models and sat 25 to
#:   76 ppm apart at 300 to 500 Th. Version 4 still fits mode 2 and records
#:   both models' held-out errors (:meth:`TofCalibrationHandler._choose_model`),
#:   the evidence a later rule per instrument needs.
#:
#: It puts every record of version 3 off the TOF re-calibration's target
#: (``recalibrate_tof``), so the curves stored are refitted: the sites had
#: not been re-calibrated yet when it came.
#:
#: Version 5 reads a calibrant line the peak list holds as several peaks at
#: the centre of its parts, where the overlap filter dropped them all
#: (``tof_line_parts``, MAS-2007): on one APi-TOF, Br3-, its bromide set's
#: heaviest calibrant, in nearly every file. A file in which no calibrant is
#: split that way is fitted as version 4 fitted it. The sites had still not
#: been re-calibrated.
#:
#: The automatic calibration's single attempt on a TOF file
#: (``calibration_attempts``, MAS-1765) made no version of its own, on
#: purpose: a fit made at the first attempt is the same before and after
#: that change, and only a file whose fit needed a wider tolerance now gets
#: none, and keeps the axis it has.
TOF_CALIBRATION_NODE_VERSION = 5

#: The TOF models the node fits, by Tofwerk mode, as a TOF fit's record names
#: its model (``quality.model``). ``tof_to_mass`` evaluates more of them.
TOF_MODEL_EQUATIONS = {0: "i = p1*sqrt(m) + p2", 2: "i = p1*m^p3 + p2"}

#: The fewest calibrant ions the two models are compared on. Left one out,
#: three remain for mode 2's three parameters, at three places on the axis:
#: what makes a calibrant here is its ion, as the two lines of a bromide ion
#: read the axis at one place. Fewer, and the record compares none.
TOF_MODE2_MIN_IONS = 4

#: Mean retained residuals closer than this rank two subsets of calibrants as
#: equally consistent. A subset the fit can absorb whole is fitted exactly - an
#: Orbitrap subset of one always is - and what is left of its residual is
#: rounding, around 1e-10 ppm. The step is far above that and far below any
#: residual that says something about the calibrants.
SUBSET_RESIDUAL_RESOLUTION_PPM = 1e-6

#: Local-dominance guard for Orbitrap candidate peaks. FTMS centroiding of
#: short transients leaves weak sidelobe ("satellite") peaks around every
#: intense centroid; they can carry SNR far above the calibration threshold
#: while being orders of magnitude weaker than their parent. A candidate is
#: rejected when a peak at least ORBI_DOMINANCE_RATIO times more intense lies
#: within ORBI_DOMINANCE_WINDOW_PPM: either that stronger peak is the real
#: calibrant (and wins the max-intensity match itself), or the candidate is
#: its sidelobe - in both cases the candidate must not anchor the fit. Real
#: calibrants are unaffected because sidelobes are never within a factor
#: ORBI_DOMINANCE_RATIO of their parent's intensity.
ORBI_DOMINANCE_WINDOW_PPM = 100.0
ORBI_DOMINANCE_RATIO = 10.0

#: Warnings for a calibration that has nothing to calibrate against. Reported
#: the same way as "The sample file has no peaks.": no fit, no stats, nothing
#: written, and the controller turns the warning into an API warning.
EMPTY_CALIBRATION_COLLECTION_WARNING = (
    "Calibration collection is empty - nothing to calibrate against."
)
#: Both causes belong in the text: the isotopes are selected by the mode's
#: mechanisms *and* by the resolution the instrument dictates, so a collection
#: that only carries HIGH-resolution isotopes fails on a TOF sample for a
#: reason that has nothing to do with the ionization mode.
NO_CALIBRATION_ISOTOPES_WARNING = (
    "Calibration collection has no isotopes for this ionization mode at the "
    "instrument's resolution - nothing to calibrate against."
)


class BaseCalibrationHandler:
    #: Local-dominance guard (see ORBI_DOMINANCE_WINDOW_PPM). Disabled here
    #: (window 0); instrument handlers whose peak lists carry sidelobe
    #: artifacts override these.
    _dominance_window_ppm: float = 0.0
    _dominance_ratio: float = 0.0

    def __init__(
        self,
        filename: str,
        params: CalibrationFitParams | None = None,
        notification: UserNotification | None = None,
    ):
        self.filename = filename
        self.params = params
        self.notification = notification
        self.fit_result = None
        self.stats = None
        self.error = None
        self.warning = None
        #: How each scan stream of the sample's polarity came by its factor,
        #: for a file fitted stream by stream; None for any other.
        self.segments: list[dict] | None = None
        #: What a TOF fit was made on, for its record's quality block
        #: (``TofCalibrationHandler._fitted_on``); None for any other.
        self.fitted_on: dict | None = None
        #: The calibration collection's compounds a file need not hold
        #: (:meth:`_resolve_calibration_isotopes`).
        self.optional_anchor_ids: frozenset[str] = frozenset()
        #: The calibrant cap in effect and what it left out, for the record's
        #: quality block (:meth:`_leave_out_bright_calibrants`); None until a
        #: fit got as far as its calibrants.
        self.calibrant_cap: dict | None = None
        #: The offset an Orbitrap fit's calibrants carry beside its factor,
        #: reported and not applied (:func:`offset_report`); None for a TOF
        #: fit and for a fit that found none.
        self.offset: dict | None = None

    def _calibration_lock_path(self) -> str:
        """Path naming the lock that guards a whole ``apply`` for this sample.

        The file library names it (``mascope_file.io.mz_calibration_lock_path``),
        because an apply is not alone in taking it: a fill of the file's peak
        store that met a rewritten m/z axis waits for it before it reads the
        file again (``mascope_signal.compute.load_peak_timeseries``).
        """
        return m_io.mz_calibration_lock_path(self.filename)

    def _detection_lock_path(self) -> str:
        """Path naming the lock a detection of this sample's peaks holds.

        A detection reads the calibration the file records when it begins,
        places its peaks by it - a stream's by the stream's factor - and
        holds this lock until the store it built is written
        (``mascope_signal.peak.compute_peaks``). An apply that landed in
        between would move the store the detection is about to replace and
        record its calibration over it, and the new store would sit on the
        old calibration under the new record: every read and match of the
        file after it off by the factor. So an apply holds this lock as
        well, and a detection and an apply of one file never overlap.

        It is taken before the calibration lock, never after it
        (``mascope_file.io.peak_detection_lock_path`` says why), and it is
        the first thing an apply takes, so an apply that gives up waiting
        for it has written nothing.

        How long it waits is how long a detection runs: from seconds to
        minutes for a large file. Where another process detects - the file
        converter, or another backend worker - the wait is bounded by
        ``mascope_file.io.ZARR_PROCESS_LOCK_TIMEOUT``, and an apply that
        reaches it fails with a TimeoutError and is applied again once the
        peaks are in. Where a thread of this process detects, the wait is
        for the thread lock, and lasts until the detection ends. Either way
        it is a background task's wait, not a request's.
        """
        return m_io.peak_detection_lock_path(self.filename)

    def _guarded_apply(self, fit: dict):
        """Run ``_apply_sync`` under a lock covering the whole recalibration.

        ``_apply_sync`` reads the stored calibration, rewrites several m/z
        axes, and only then records the new one - an unguarded
        read-modify-write. It used to be serialised for free: the body ran on
        the event loop with no await in it, so no other coroutine in the worker
        could interleave. Offloading it to a thread gives that up, and gives it
        up more completely than a yield point would, because two callers get
        two pool threads and run at the same time. On the Orbitrap path the
        factor is cumulative, so two applies admitted past
        ``_is_calibration_already_applied`` scale the axis twice while the
        properties record one application.

        The per-array ``zarr_write_lock`` inside does not cover this: it is
        released between arrays and keyed per store. This one is keyed on the
        sample and held across the lot, and being the same inter-process lock
        the writes use, it also excludes a sibling worker or the file
        converter - which the event loop never did.

        A detection of the file's peaks is kept out too, by the lock it
        holds (:meth:`_detection_lock_path`), taken first.
        """
        with (
            m_io.zarr_write_lock(self._detection_lock_path()),
            m_io.zarr_write_lock(self._calibration_lock_path()),
        ):
            # The signal library caches a sum signal under this same lock, so
            # that one made across an apply is not kept on the axis the apply
            # is replacing. This thread makes some itself, and says it holds
            # the lock already.
            with m_compute.holding_mz_calibration_lock(self._calibration_lock_path()):
                return self._apply_sync(fit)

    def _nothing_to_calibrate_against(self, warning: str) -> None:
        """Record a calibration that never got as far as matching.

        Leaves the handler in the same state as the no-peaks path: no fit and
        no stats, so nothing is applied and nothing is written, while
        ``calibration_mz_fit`` turns the warning into an API warning for the
        caller (dialog message for a manual run, failure marker for the
        automatic pipeline).
        """
        self.fit_result = None
        self.stats = None
        self.warning = warning

    async def _resolve_calibration_isotopes(self) -> pd.DataFrame | None:
        """Target isotopes of the configured calibration collection.

        Returns ``None`` - having recorded the matching warning - when there is
        nothing to calibrate against, either because the collection holds no
        compounds or because none of them has an isotope for this ionization
        mode and instrument resolution. Both cases must stop here: an empty
        compound list used to be dropped from the isotope query as falsy, which
        fitted the sample against *every* target isotope in the database,
        across all collections and workspaces; an empty isotope result then
        built a column-less DataFrame and crashed the request.

        :return: Isotopes to calibrate against, or None when there are none.
        :rtype: pd.DataFrame | None
        """
        target_compounds_result = await get_target_compound_in_target_collection(
            target_collection_id=self.params.calibration_collection_id,
        )
        target_compound_ids = [
            item["target_compound_id"] for item in target_compounds_result["data"]
        ]
        # The anchors a file need not hold, by compound
        # (TargetCompoundInTargetCollection.optional_anchor)
        self.optional_anchor_ids = frozenset(
            item["target_compound_id"]
            for item in target_compounds_result["data"]
            if item.get("optional_anchor")
        )
        if not target_compound_ids:
            self._nothing_to_calibrate_against(EMPTY_CALIBRATION_COLLECTION_WARNING)
            return None

        instrument_type = m_name.get_instrument_type(self.filename)
        match instrument_type:
            case "tof":
                isotope_resolution = "LOW"
            case "orbi":
                isotope_resolution = "HIGH"

        target_isotopes_result = await get_target_isotopes(
            target_compound_ids=target_compound_ids,
            ionization_mechanism_ids=self.params.ionization_mechanism_ids,
            resolution=isotope_resolution,
        )
        target_isotopes_df = pd.DataFrame(target_isotopes_result["data"])
        if target_isotopes_df.empty:
            self._nothing_to_calibrate_against(NO_CALIBRATION_ISOTOPES_WARNING)
            return None
        return target_isotopes_df

    async def _match_calibration_compounds(
        self,
        target_isotopes_df: pd.DataFrame,
        stream: str | None = None,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Match calibration compounds in the sample file.

        :param target_isotopes_df: Non-empty isotopes of the calibration
            collection, as resolved by :meth:`_resolve_calibration_isotopes`.
        :type target_isotopes_df: pd.DataFrame
        :param stream: The one scan stream of a per-stream store to match
            in, by its key; None matches in the file's peaks as a load of
            the store answers them.
        :type stream: str | None
        """
        peaks = await self._load_and_filter_peaks(
            target_mzs=self._search_targets(target_isotopes_df),
            stream=stream,
            isotopes=target_isotopes_df,
        )
        # A row of one stream is fitted on what the stream read, which is
        # not always where the store keeps the row
        read_at = (
            None
            if stream is None
            else await asyncio.to_thread(self._stream_readings, stream)
        )

        match_df = target_isotopes_df.copy().assign(
            sample_peak_id=np.nan,
            sample_peak_mz=np.nan,
            sample_peak_intensity=np.nan,
            sample_peak_intensity_relative=np.nan,
            match_abundance_error=np.nan,
            match_mz_error=np.nan,
            match_score=np.nan,
            sample_peak_tof=np.nan,
            sample_peak_snr=np.nan,
            matched_peak_idx=np.nan,
        )

        def _averaged_peaks_dict():
            averaged_peaks = peaks.mean(dim="time").compute()
            places = averaged_peaks.mz.values
            return {
                "mz": (
                    places
                    if read_at is None
                    else np.array(
                        [read_at.get(float(place), place) for place in places]
                    )
                ),
                "tof": averaged_peaks.tof.values,
                "snr": averaged_peaks.signal_to_noise.values,
                "intensity": averaged_peaks.values,
            }

        averaged_peaks_dict = await asyncio.to_thread(_averaged_peaks_dict)
        match_df = self._match_isotopes(match_df, averaged_peaks_dict)

        matched_mask = ~match_df["sample_peak_mz"].isna()
        if matched_mask.any():
            match_df = match_df[matched_mask]
            match_df = calculate_match_stats(match_df)
        else:
            # No calibration peaks matched
            # Return empty DataFrame for both match_df and good_matches_df
            return match_df.iloc[0:0], match_df.iloc[0:0]

        # Ensure correct dtypes for match_df columns to avoid warnings
        match_df = match_df.astype(
            {
                "sample_peak_id": "string",
                "sample_peak_mz": "float64",
                "sample_peak_intensity": "float64",
                "sample_peak_intensity_relative": "float64",
                "match_abundance_error": "float64",
                "match_mz_error": "float64",
                "match_score": "float64",
                "sample_peak_tof": "float64",
                "sample_peak_snr": "float64",
            }
        )
        # Fill np.nan with serializable defaults for unmatched isotopes
        default_unmatched_params = UnmatchedIsotopeParams().model_dump()
        match_df = match_df.fillna(default_unmatched_params)
        match_df = self._one_reading_per_peak(match_df)

        good = (
            (match_df.relative_abundance >= self.params.isotope_abundance_min)
            & (match_df.sample_peak_intensity >= self.params.peak_intensity_min)
            & (abs(match_df.match_mz_error) <= self._search_window_ppm)
        )
        score_floor = self._match_score_floor
        if score_floor is not None:
            good &= match_df.match_score >= score_floor
        good_matches_df = match_df[good]

        return match_df, good_matches_df

    @property
    def _match_score_floor(self) -> float | None:
        """The match score a line needs to be a good match: the parameters'
        ``match_score_min`` here; None, for no floor, on a TOF
        (:class:`TofCalibrationHandler`)."""
        return self.params.match_score_min

    @property
    def _search_window_ppm(self) -> float:
        """How far from where the file's axis puts a line a peak is looked for.

        The refine window here; the TOF node searches wider
        (:class:`TofCalibrationHandler`).
        """
        return self.params.refine_window

    def _search_targets(self, target_isotopes_df: pd.DataFrame) -> pd.Series:
        """The exact m/z the candidate peaks are looked for near: every
        isotope's."""
        return target_isotopes_df.mz

    def _match_isotopes(self, match_df: pd.DataFrame, peaks: dict) -> pd.DataFrame:
        """Match each isotope to the most intense peak within the refine
        window of where the file's axis puts it (:meth:`_match_max_in_range`).

        :param match_df: The isotopes, with empty match columns.
        :param peaks: The candidate peaks' ``mz``, ``tof``, ``snr`` and
            ``intensity``, as arrays.
        :return: The isotopes, with the match columns of each matched one set.
        """
        return match_df.apply(
            self._match_max_in_range,
            args=(peaks,),
            axis=1,
        ).reset_index(drop=True)

    @staticmethod
    def _one_reading_per_peak(match_df: pd.DataFrame) -> pd.DataFrame:
        """Keep one reading of each sample peak: the one that makes it a main line.

        Several ions of a calibration collection can match the same peak. An
        ion reached through two mechanisms does, and so does the main line of
        one calibrant that is also a minor isotope line of another - a labelled
        reagent beside its unlabelled compound, a cluster that is also an
        adduct. A peak gives the fit one point, and the abundance floor that
        follows judges it by the reading kept here, so the reading kept is the
        one with the highest relative abundance: the peak is then dropped only
        if no ion of the collection reads it as a line worth calibrating on.

        Readings of equal abundance are told apart by the m/z error and then
        the isotope formula, which are the same wherever the collection is
        loaded. The ion id comes last, and only between readings that give the
        fit the same point: it is generated per database, so anything it
        decided would differ from one server to the next.

        :param match_df: Matched isotopes, one row per reading of a peak.
        :type match_df: pd.DataFrame
        :return: One row per sample peak, ordered by peak m/z.
        :rtype: pd.DataFrame
        """
        return (
            match_df.assign(_abs_mz_error=match_df["match_mz_error"].abs())
            .sort_values(
                by=[
                    "sample_peak_mz",
                    "relative_abundance",
                    "_abs_mz_error",
                    "target_isotope_formula",
                    "target_ion_id",
                ],
                ascending=[True, False, True, True, True],
            )
            .drop_duplicates(subset="sample_peak_mz", keep="first")
            .drop(columns="_abs_mz_error")
            .reset_index(drop=True)
        )

    async def _load_and_filter_peaks(
        self,
        target_mzs: pd.Series,
        stream: str | None = None,
        isotopes: pd.DataFrame | None = None,
    ):
        """Load peak timeseries of the potential calibration peaks.

        Performs filtering based on:
        - Polarity: Only peaks matching the specified polarity are retained.
        - SNR threshold: Only peaks with signal-to-noise ratio above the specified
            threshold are retained.
        - m/z proximity: Only peaks within the refine window (in ppm) of any target
            m/z are retained.
        - Local dominance: peaks in the shadow of a much stronger nearby peak
            (sidelobe artifacts) are rejected.
        - Instrument resolution: peaks that are too close to each other based on
            the instrument resolution.

        :param target_mzs: Series of target m/z values to be matched against the sample peaks.
        :type target_mzs: pd.Series
        :param stream: The one scan stream to take the peaks of, by its
            key, and to read them over the scans of; see
            :meth:`_peaks_to_match`.
        :type stream: str | None
        :param isotopes: The calibrants' isotopes, which tell a TOF file's
            overlapping peaks that are one line from two ions
            (:meth:`TofCalibrationHandler._filter_overlapping_peaks`).
        :type isotopes: pd.DataFrame | None
        :return: DataArray containing detected peaks with their m/z, intensity, and time information.
        :rtype: xarray.DataArray
        """
        # Offloaded through the filters, not just the load. `load_peak_data`
        # returns a dask-backed dataset, so the store reads happen where its
        # variables are evaluated - `signal_to_noise.values` in the SNR filter
        # and `sum_peak_heights.values` in the dominance filter, plus that
        # filter's per-candidate searchsorted loop. Wrapping only the loader
        # would move the metadata into the thread and leave every chunk read
        # on the event loop.
        candidate_mzs = await asyncio.to_thread(
            self._sync_load_and_filter_peaks, np.asarray(target_mzs), stream
        )
        # Stays on the loop: it awaits the instrument config.
        candidate_mzs = await self._filter_overlapping_peaks(
            candidate_mzs, stream, isotopes
        )

        peak_timeseries = await self._load_peak_timeseries(candidate_mzs, stream=stream)
        peak_timeseries = await asyncio.to_thread(
            self._drop_empty_peak_timeseries, peak_timeseries
        )

        return self._extract_intensity(peak_timeseries)

    def _sync_load_and_filter_peaks(
        self, target_mzs: np.ndarray, stream: str | None = None
    ) -> np.ndarray:
        """Synchronous body of :meth:`_load_and_filter_peaks` up to the awaits.

        One unit so the lazy dataset is both opened and evaluated in the worker
        thread. See the call site for why the split matters.
        """
        peak_data = self._peaks_to_match(stream)

        candidate_mzs = self._filter_mzs_by_polarity_and_snr(peak_data)
        candidate_mzs = self._filter_mzs_by_refine_window(candidate_mzs, target_mzs)
        return self._filter_dominated_peaks(candidate_mzs, peak_data)

    def _peaks_to_match(self, stream: str | None = None):
        """The peaks calibrants are looked for among.

        The file's peaks as a load of the store answers them, or, for a fit
        that goes stream by stream, every peak of one stream: the ones its
        composite takes from another stream included. A stream is calibrated
        on what it read, wherever in its range, and a calibrant it holds
        calibrates it whether or not the stitched spectrum shows that
        reading.

        The rows are found by their place on the store's axis, as everything
        finds them, which for a row of one stream is not always what the
        stream read there (:meth:`_stream_readings`).

        :param stream: The stream's key, or None
        :type stream: str | None
        :return: The peak dataset
        """
        if stream is None:
            return m_io.load_peak_data(self.filename)
        peak_data = m_io.load_peak_data(self.filename, composite=False)
        index = m_compute.peak_store_streams(peak_data).index(stream)
        return peak_data.isel(mz=np.flatnonzero(peak_data.stream.values == index))

    def _stream_readings(self, stream: str) -> dict[float, float]:
        """What one scan stream read at each of its rows, by the row's place.

        A reading the composite leaves out can have been set beside the row
        it would have passed (``mascope_signal.peak.rows_set_apart``), so
        the m/z a stream's fit is made on is the one it recorded times the
        factor it carries (``mascope_signal.compute.recorded_mz``), and the
        place is only where the row is found. Fitted on the place, a stream
        whose calibrant was set apart would be moved by how far the two
        streams disagree about that ion.

        :param stream: The stream's key
        :type stream: str
        :return: The reading of each of the stream's rows, on the factor the
            stream carries, by the row's place on the store's axis
        :rtype: dict[float, float]
        """
        peak_data = self._peaks_to_match(stream)
        calibration = peak_data.attrs["props"]["mz_calibration"]
        read = m_compute.recorded_mz(peak_data, calibration) * m_factor.stream_factor(
            calibration, stream
        )
        return dict(zip(peak_data.mz.values.tolist(), read.tolist()))

    def _filter_mzs_by_polarity_and_snr(self, peak_data) -> np.ndarray:
        """Filter m/z values based on polarity and signal-to-noise ratio (SNR) thresholds."""
        all_mzs = peak_data.mz.values
        polarity_mask = peak_data.polarity == self.params.polarity
        snr_mask = peak_data.signal_to_noise.values >= self.params.snr_threshold
        return all_mzs[polarity_mask & snr_mask]

    def _filter_dominated_peaks(
        self,
        peak_mzs: np.ndarray,
        peak_data,
    ) -> np.ndarray:
        """Reject candidates that sit in the shadow of a much stronger peak.

        A candidate is dominated when a same-polarity peak at least
        ``_dominance_ratio`` times more intense lies within
        ``_dominance_window_ppm`` of it. Such candidates are sidelobe
        artifacts of the stronger peak (or minor peaks unresolvable from its
        sidelobes) and must not anchor the fit. The comparison runs against
        the full same-polarity peak list without the SNR gate, so a true
        calibrant outside the refine window still disqualifies its in-window
        sidelobes. No-op when the handler's dominance window is 0.

        :param peak_mzs: Candidate calibration peak m/z values.
        :type peak_mzs: np.ndarray
        :param peak_data: Full peak dataset with mz, polarity and
            sum_peak_heights.
        :return: Candidates without dominated peaks.
        :rtype: np.ndarray
        """
        if self._dominance_window_ppm <= 0 or peak_mzs.size == 0:
            return peak_mzs

        polarity_mask = (peak_data.polarity == self.params.polarity).values
        all_mzs = peak_data.mz.values[polarity_mask]
        all_heights = np.nan_to_num(
            peak_data.sum_peak_heights.values[polarity_mask], nan=0.0
        )

        order = np.argsort(all_mzs)
        sorted_mzs = all_mzs[order]
        sorted_heights = all_heights[order]

        keep_mask = np.ones(peak_mzs.size, dtype=bool)
        for i, mz in enumerate(peak_mzs):
            window = self._dominance_window_ppm * 1e-6 * mz
            lo = np.searchsorted(sorted_mzs, mz - window, side="left")
            hi = np.searchsorted(sorted_mzs, mz + window, side="right")
            neighborhood = sorted_heights[lo:hi]
            if neighborhood.size == 0:
                continue
            own_height = neighborhood[np.argmin(np.abs(sorted_mzs[lo:hi] - mz))]
            keep_mask[i] = neighborhood.max() < self._dominance_ratio * own_height
        return peak_mzs[keep_mask]

    def _filter_mzs_by_refine_window(
        self,
        peak_mzs: np.ndarray,
        target_mzs: np.ndarray,
    ) -> np.ndarray:
        """Filter m/z values to retain only those within the search window of
        any target m/z: the refine window, or the TOF node's wider one
        (:attr:`_search_window_ppm`)."""
        mz_mask = np.any(
            np.abs(peak_mzs[:, None] - target_mzs[None, :])
            <= self._search_window_ppm * 1e-6 * target_mzs[None, :],
            axis=1,
        )
        return peak_mzs[mz_mask]

    async def _filter_overlapping_peaks(
        self,
        peak_mzs: np.ndarray,
        stream: str | None = None,
        isotopes: pd.DataFrame | None = None,
    ) -> np.ndarray:
        """Filter out peaks that are too close to each other based on the instrument resolution.

        :param stream: The one scan stream the peaks are of, whose own
            instrument function then says how wide they are; None for the
            peaks of the polarity, each as wide as the stream it came from.
        :param isotopes: The calibrants' isotopes, which only the TOF node
            reads (:class:`TofCalibrationHandler`).
        """
        if peak_mzs.size <= 1:
            return peak_mzs
        _, resolution_function = await read_instrument_functions(
            self.filename, polarity=self.params.polarity, stream=stream
        )
        return self._remove_overlapping_mzs(
            peak_mzs, resolution_function, reach_ppm=self._overlap_reach_ppm
        )

    @property
    def _overlap_reach_ppm(self) -> float | None:
        """How far from a peak the overlap filter looks for a neighbour, in
        ppm: None for one peak width, however wide. The TOF node caps it
        (:class:`TofCalibrationHandler`)."""
        return None

    @staticmethod
    def _remove_overlapping_mzs(
        peak_mzs: np.ndarray,
        resolution_function,
        reach_ppm: float | None = None,
    ) -> np.ndarray:
        """Remove peaks that are too close to each other based on the instrument resolution.

        Two peaks overlap when their FWHM envelopes do, and both are removed.
        With ``reach_ppm``, an envelope is at most that wide, so two peaks
        further apart than it never overlap.
        """
        sorted_mzs = np.sort(peak_mzs)
        overlap_with_next = BaseCalibrationHandler._overlaps_with_next(
            sorted_mzs, resolution_function, reach_ppm
        )
        keep_mask = np.ones(sorted_mzs.size, dtype=bool)
        keep_mask[:-1] &= ~overlap_with_next
        keep_mask[1:] &= ~overlap_with_next
        return sorted_mzs[keep_mask]

    @staticmethod
    def _overlaps_with_next(
        sorted_mzs: np.ndarray,
        resolution_function,
        reach_ppm: float | None = None,
    ) -> np.ndarray:
        """Whether each peak overlaps the next, as
        :meth:`_remove_overlapping_mzs` has it.

        :param sorted_mzs: The peaks' m/z, ascending, (N,).
        :return: (N - 1,)
        """
        fwhm = sorted_mzs / resolution_function(sorted_mzs)
        if reach_ppm is not None:
            fwhm = np.minimum(fwhm, reach_ppm * 1e-6 * sorted_mzs)
        left_edges = sorted_mzs - fwhm / 2
        right_edges = sorted_mzs + fwhm / 2

        return np.logical_and(
            right_edges[:-1] >= left_edges[1:],
            left_edges[:-1] <= right_edges[1:],
        )

    async def _load_peak_timeseries(
        self, peak_mzs: np.ndarray, stream: str | None = None
    ):
        """Load peak timeseries for the given m/z values and filter to scan timestamps.

        :param stream: Key of the scan stream the peaks are of, whose own
            scans they are then read over; None reads them over the scans of
            the polarity.
        """
        scan_timestamps = await asyncio.to_thread(
            m_compute.get_scan_timestamps, self.filename, **self._scans(stream)
        )
        return (await m_compute.load_peak_timeseries(self.filename, peak_mzs)).sel(
            time=scan_timestamps, method="nearest"
        )

    def _scans(self, stream: str | None = None) -> dict:
        """The scans a fit reads its calibrants over: the stream's, or the polarity's.

        :param stream: Key of the scan stream the fit is of, or None for a
            fit of the whole file
        :return: The selection, as keyword arguments of the readers
        """
        return (
            {"polarity": self.params.polarity} if stream is None else {"stream": stream}
        )

    def _mean_tic_per_scan(self) -> float:
        """Mean TIC per scan of a fit of the whole file, over the polarity's scans.

        A calibrant's intensity is its mean over the scans of the polarity
        (:meth:`_load_peak_timeseries`), so its share is of the mean TIC of
        those same scans: not of their sum, which grows with the file's
        length, and not of every scan, which on a polarity-switching file
        mixes in the other polarity's ion current (GitHub #2949). A fit of
        one stream reads its own stream's TIC instead.
        """
        _, tic_per_scan = m_compute.get_tic_per_scan(self.filename, **self._scans())
        return float(np.mean(tic_per_scan))

    def _drop_empty_peak_timeseries(self, peak_timeseries):
        """Drop peaks with empty timeseries (all None values)
        for orbi_zarr, tof_zarr sample file types.
        """
        sample_file_type = m_name.get_sample_file_type(self.filename)
        if sample_file_type in ["orbi_zarr", "tof_zarr"]:
            return peak_timeseries.dropna(dim="mz", how="all")
        return peak_timeseries

    def _extract_intensity(self, peak_timeseries: "xarray.Dataset") -> "Dataarray":  # type: ignore # noqa: F821
        """
        Extract peak intensities from the timeseries dataset based on the instrument type.

        Each peak's signal-to-noise ratio comes along as a coordinate, so a
        match says how far its peak stood above the noise.

        :param peak_timeseries: Timeseries dataset of peaks.
        :type peak_timeseries: xarray.Dataset
        :return: DataArray of peak intensities (either heights or areas).
        :rtype: xarray.DataArray
        """
        instrument_type = m_name.get_instrument_type(self.filename)

        match instrument_type:
            case "orbi":
                intensity = peak_timeseries.peak_heights
            case "tof":
                intensity = peak_timeseries.peak_areas
        return intensity.assign_coords(signal_to_noise=peak_timeseries.signal_to_noise)

    def _match_max_in_range(
        self,
        isotope_row: pd.Series,
        peaks: dict,
    ):
        """Match the isotope to the peak with the highest intensity within the m/z tolerance range."""
        target_mz = isotope_row["mz"]
        mz_tolerance = self.params.refine_window * 1e-6 * target_mz

        delta_mz = np.abs(peaks["mz"] - target_mz)
        # Increase the threshold by one float step to include peaks that are exactly on the boundary
        in_range_mask = delta_mz <= mz_tolerance + np.finfo(float).eps * target_mz
        mz_in_range = peaks["mz"][in_range_mask]
        tof_in_range = peaks["tof"][in_range_mask]
        snr_in_range = peaks["snr"][in_range_mask]
        intensity_in_range = peaks["intensity"][in_range_mask]

        if np.any(in_range_mask):
            max_peak_idx = np.argmax(intensity_in_range)
            isotope_row["sample_peak_mz"] = mz_in_range[max_peak_idx]
            isotope_row["sample_peak_tof"] = tof_in_range[max_peak_idx]
            isotope_row["sample_peak_snr"] = snr_in_range[max_peak_idx]
            isotope_row["sample_peak_intensity"] = intensity_in_range[max_peak_idx]
            isotope_row["matched_peak_idx"] = max_peak_idx

        return isotope_row

    @abstractmethod
    def _fit_matches(self, matches_df: pd.DataFrame) -> tuple[dict, dict]:
        pass

    @abstractmethod
    def _evaluate_fit(self, matches_df: pd.DataFrame, fit_result: dict) -> dict:
        pass

    @property
    @abstractmethod
    def _minimum_calibration_points(self) -> int:
        pass

    def _build_calibration_df(
        self,
        matches_df: pd.DataFrame,
        fit_stats: dict,
    ) -> pd.DataFrame:
        """Build a DataFrame containing calibration results and statistics for each matched peak."""
        return matches_df.copy().assign(
            calibration_mz=fit_stats["new_mz"],
            calibration_mz_error=fit_stats["post_dmz"],
            mz_error_diff=abs(fit_stats["post_dmz"]) - abs(fit_stats["pre_dmz"]),
        )

    def _leave_out_bright_calibrants(
        self, matches_df: pd.DataFrame
    ) -> tuple[pd.DataFrame, dict]:
        """Leave out the calibrant lines brighter than the cap.

        The cap is the params' (``MzCalibrationParams.calibrants_over_cap``):
        a line's share of the ion current, ``calibrant_to_tic``, or its
        intensity. The brightest lines are the worst calibrants
        (``calibration_config.ORBI_CALIBRANT_TIC_SHARE_MAX`` has the
        measurement), and a fit that is a median of its lines lands between
        them and the weaker ones.

        A cap that would leave fewer lines than the fit needs is set aside,
        and the fit made on every line, as with no cap. A fit on the bright
        lines is the one the file had before there was a cap, and the
        quality bar still judges it; no fit at all would leave the file
        uncalibrated for want of a dimmer calibrant.

        :param matches_df: The matched calibrants, with ``calibrant_to_tic``.
        :return: The lines the fit goes on, and what the cap did, for the
            fit's quality block: the cap in effect (``tic_share_max``,
            ``peak_intensity_max``), how many lines it left out
            (``n_excluded``), and whether it was set aside (``fell_back``),
            when it left out none.
        """
        over = self.params.calibrants_over_cap(
            matches_df["sample_peak_intensity"], matches_df["calibrant_to_tic"]
        )
        kept = matches_df[~over]
        fell_back = bool(over.any()) and len(kept) < self._minimum_calibration_points
        if fell_back:
            kept = matches_df
        return kept, {
            "tic_share_max": _finite_or_none(self.params.calibrant_tic_share_max),
            "peak_intensity_max": _finite_or_none(self.params.peak_intensity_max),
            "n_excluded": 0 if fell_back else int(over.sum()),
            "fell_back": fell_back,
        }

    def _mz_error_mask(self, calibration_df: pd.DataFrame) -> pd.Series:
        """Create a boolean mask to identify matches with acceptable calibration m/z error."""
        return (
            calibration_df["calibration_mz_error"].abs()
            <= self.params.mz_error_tolerance
        )

    def _candidate_subset_sizes(self, total_points: int) -> range:
        """Generate a range of subset sizes to consider for small sample calibration fitting."""
        min_points = self._minimum_calibration_points
        return range(total_points - 1, min_points - 1, -1)

    def _select_from_many_matches(self, matches_df: pd.DataFrame) -> pd.DataFrame:
        """Select matches with acceptable residuals after fitting all matches."""
        fit_result, _ = self._fit_matches(matches_df)
        evaluated_df = self._build_calibration_df(
            matches_df,
            self._evaluate_fit(matches_df, fit_result),
        )
        retained_df = evaluated_df[self._mz_error_mask(evaluated_df)].copy()
        if retained_df.empty:
            return matches_df.copy()
        return retained_df

    def _select_from_few_matches(self, matches_df: pd.DataFrame) -> pd.DataFrame:
        """Implements an Exact RANSAC (random sample consensus) algorithm by evaluating all
        possible subsets of matches and selecting the one with the best combination of number
        of matches and residual errors that meet the m/z error tolerance criteria.

        The number of combinations for <=5 matches is manageable for a brute force search,
        thus we do not implement a random sampling approach as in traditional RANSAC.

        Among consistent subsets of one size, the one that agrees with itself
        best wins. A subset the fit absorbs whole leaves nothing to tell it by:
        every calibrant fits itself, so an Orbitrap file whose calibrants
        disagree pairwise offers as many perfect one-point fits as it has
        calibrants. Those are ranked by the correction they ask for, the
        smallest first - an axis is far likelier nearly right than far off,
        and a match that needs a large correction is likelier a neighbouring
        peak than the calibrant.
        """
        fit_result, _ = self._fit_matches(matches_df)
        fit_stats = self._evaluate_fit(matches_df, fit_result)
        unfiltered_calibration_df = self._build_calibration_df(matches_df, fit_stats)

        all_peaks_within_tolerance = self._mz_error_mask(
            unfiltered_calibration_df
        ).all()
        if all_peaks_within_tolerance:
            return matches_df

        # Reset index to ensure correct indexing when evaluating subsets
        matches_df = matches_df.reset_index(drop=True)
        pre_fit_errors = np.abs(np.asarray(fit_stats["pre_dmz"], dtype=float))
        best_candidate = None
        all_indices = tuple(range(len(matches_df)))
        for subset_size in self._candidate_subset_sizes(len(matches_df)):
            for subset_indices in combinations(all_indices, subset_size):
                matches_subset = matches_df.iloc[list(subset_indices)].copy()
                subset_fit_result, _ = self._fit_matches(matches_subset)
                calibration_candidates_df = self._build_calibration_df(
                    matches_df,
                    self._evaluate_fit(matches_df, subset_fit_result),
                )
                retained_mask = calibration_candidates_df.index.isin(subset_indices)
                retained_errors = calibration_candidates_df.loc[
                    retained_mask, "calibration_mz_error"
                ].abs()
                excluded_errors = calibration_candidates_df.loc[
                    ~retained_mask, "calibration_mz_error"
                ].abs()

                retained_consistent = bool(
                    np.all(retained_errors <= self.params.mz_error_tolerance)
                )
                excluded_inconsistent = excluded_errors.empty or bool(
                    np.all(excluded_errors > self.params.mz_error_tolerance)
                )
                if not (retained_consistent and excluded_inconsistent):
                    continue

                # Score candidates based on:
                # - first by number of retained matches (higher is better)
                # - then by lower mean retained error, counted in steps of
                #   SUBSET_RESIDUAL_RESOLUTION_PPM so that rounding left by an
                #   exact fit does not rank one subset above another
                # - then by lower mean error of the retained matches before
                #   the fit, the smaller correction
                # Subsets still level are told apart by nothing measured; the
                # first one met is kept, in the order of the matches.
                retained_error_steps = round(
                    float(retained_errors.mean()) / SUBSET_RESIDUAL_RESOLUTION_PPM
                )
                candidate_score = (
                    len(subset_indices),
                    -retained_error_steps,
                    -float(pre_fit_errors[retained_mask].mean()),
                )
                if best_candidate is None or candidate_score > best_candidate[0]:
                    best_candidate = (
                        candidate_score,
                        calibration_candidates_df.loc[retained_mask].copy(),
                    )

            # If we found at least one valid candidate at this
            # subset_size, we can stop. Any smaller subset_size will result
            # in a lower 'best_score' due to the length component.
            if best_candidate is not None:
                return best_candidate[1]

        # No subset found that cleanly separates in-tolerance from out-of-tolerance points.
        # Signal that calibration should be skipped by returning an empty DataFrame
        # (upstream callers treat an empty set as "not enough calibration peaks").
        self.warning = (
            "No suitable subset of calibration peaks found; skipping calibration."
        )
        return matches_df.iloc[0:0]

    def _select_retained_matches(self, matches_df: pd.DataFrame) -> pd.DataFrame:
        """Splits the logic for selecting retained matches based on the number of matches"""
        if len(matches_df) <= LARGE_SAMPLE_SIZE_THRESHOLD:
            return self._select_from_few_matches(matches_df)
        return self._select_from_many_matches(matches_df)

    def _fit_retained_matches(
        self,
        matches_df: pd.DataFrame,
    ) -> tuple[dict | None, pd.DataFrame]:
        """Fit the calibration model to the retained matches and build the final calibration DataFrame."""
        selected_matches_df = self._select_retained_matches(matches_df)

        # No retained points means no fit attempt.
        if selected_matches_df.empty:
            if self.warning is None:
                self.warning = "No calibration peaks found after filtering."
            return None, selected_matches_df

        # Too few for the model: the residual filter of a large sample can
        # keep a single TOF calibrant, which the two-parameter fit refuses
        # with an error. No fit instead, which the caller reports as "not
        # enough calibration peaks", a warning the pipeline retries.
        if len(selected_matches_df) < self._minimum_calibration_points:
            return None, selected_matches_df

        final_fit_result, _ = self._fit_matches(selected_matches_df)
        final_calibration_df = self._build_calibration_df(
            selected_matches_df,
            self._evaluate_fit(selected_matches_df, final_fit_result),
        )
        return final_fit_result, final_calibration_df

    def _get_summary_row(self, calibration_df):
        """Calculate summary statistics for the calibration results to be included as a summary row
        in the output."""
        match_mz_error = abs(calibration_df["match_mz_error"]).mean()
        calibration_mz_error = abs(calibration_df["calibration_mz_error"]).mean()
        mz_error_diff = abs(match_mz_error - calibration_mz_error)
        calibrant_to_tic = sum(calibration_df["calibrant_to_tic"])
        return {
            "match_mz_error": match_mz_error,
            "calibration_mz_error": calibration_mz_error,
            "mz_error_diff": mz_error_diff,
            "calibrant_to_tic": calibrant_to_tic,
        }

    @property
    def _has_peaks(self):
        """Check if the sample file contains any detected peaks that can be used for calibration."""
        peak_data = m_io.load_peak_data(self.filename)
        return not peak_data.mz.values.size == 0

    @api_controller()
    @abstractmethod
    async def fit(self):
        """Fit the m/z calibration model to the sample file and selected
        calibration compounds."""
        pass

    async def _send_progress(self, progress: float) -> None:
        if self.notification is not None:
            await send_progress_user_notification(self.notification, progress)

    @abstractmethod
    async def apply(self, fit: dict):
        """Apply the m/z calibration fit to the sample file by updating relevant m/z coordinates and calibration parameters."""
        pass

    def to_dict(self):
        return {
            "fit": self.fit_result,
            "stats": self.stats,
            "error": self.error,
            "warning": self.warning,
        }


class TofCalibrationHandler(BaseCalibrationHandler):
    """The calibration node for a TOF file.

    :param model: None for the node's own fit: the calibrants selected and
        fitted under mode 0, with mode 2 compared beside it for the record
        (:meth:`_choose_model`). A key of :data:`TOF_MODEL_EQUATIONS` for a
        fit in that mode alone, the calibrants selected under it too, as the
        calibration audit refits a file in one model
        (``tof_calibration_audit``).
    """

    def __init__(
        self,
        filename: str,
        params: CalibrationFitParams | None = None,
        notification: UserNotification | None = None,
        model: int | None = None,
    ):
        super().__init__(filename, params, notification)
        if model is not None and model not in TOF_MODEL_EQUATIONS:
            raise ValueError(
                f"Model {model} cannot be fitted; fittable: "
                f"{', '.join(str(mode) for mode in TOF_MODEL_EQUATIONS)}"
            )
        self.model = model
        #: Each model's error at the calibrants it was not fitted on, for the
        #: record (:meth:`_choose_model`); None where none were compared.
        self.model_comparison: list[dict] | None = None
        #: How the calibrants were searched for, for the record: the search
        #: window, and how many lines and ions the winning axis found
        #: (:meth:`_match_isotopes`); None until a search ran.
        self.search: dict | None = None
        #: The calibrant lines the peak list holds as several peaks, each
        #: read as one (:meth:`_filter_overlapping_peaks`).
        self.joined_lines: list[tof_line_parts.JoinedLine] = []

    @property
    def _marks_contradicted(self) -> bool:
        """Whether the search weighs each candidate against the other lines
        of its ion (``tof_calibrant_search.contradicted``), as the node does
        since its version 4. The calibration audit turns it off to reproduce
        a version-3 fit (``tof_calibration_audit``)."""
        return True

    @property
    def _search_window_ppm(self) -> float:
        """The TOF node looks for a calibrant this far from where the file's
        axis puts it: :data:`calibration_config.TOF_SEARCH_WINDOW_PPM`, not the
        refine window. Which of the peaks there is the calibrant, the
        consensus decides (:meth:`_match_isotopes`)."""
        return calibration_config.TOF_SEARCH_WINDOW_PPM

    @property
    def _match_score_floor(self) -> float | None:
        """None: a TOF fit holds its lines to no match score.

        The score is built from ``match_mz_error`` on the file's acquisition
        axis (``calculate_match_stats``), and the search takes a line as far
        as the search window from where that axis puts it: a floor would drop
        the very lines found because the axis drifted. The score is still
        computed and recorded; ``match_score_min`` is accepted and ignored.
        At its default of 0 the floor dropped nothing, so a fit at the
        defaults is the one node version 3 made.
        """
        return None

    @property
    def _overlap_reach_ppm(self) -> float | None:
        """A TOF peak is wider than the refine window, so the overlap filter
        looks no further than :data:`calibration_config.TOF_OVERLAP_REACH_PPM`
        for a neighbour: as far as it saw when the refine window bounded the
        peaks it was given, now that the search window brings it more."""
        return calibration_config.TOF_OVERLAP_REACH_PPM

    @property
    def _joins_line_parts(self) -> bool:
        """Whether overlapping peaks that are the parts of one calibrant line
        are read as that line, as the node does since its version 5. The
        calibration audit turns it off to reproduce an earlier fit
        (``tof_calibration_audit``)."""
        return True

    async def _filter_overlapping_peaks(
        self,
        peak_mzs: np.ndarray,
        stream: str | None = None,
        isotopes: pd.DataFrame | None = None,
    ) -> np.ndarray:
        """Drop the peaks that overlap, but for the parts of a calibrant line.

        The detector stores a strong line that does not match the file's peak
        shape as two peaks or more, which overlap. Those that are one line of
        a calibrant (``tof_line_parts``) are let through, and
        :meth:`_match_isotopes` reads them as one peak at their centre. Any
        other overlapping peaks are dropped.

        :param stream: Always None: a TOF file is not fitted stream by stream.
        :param isotopes: The calibrants' isotopes; None joins nothing.
        """
        self.joined_lines = []
        if peak_mzs.size <= 1:
            return peak_mzs
        resolution_function = await self._read_resolution_function()
        kept = self._remove_overlapping_mzs(
            peak_mzs, resolution_function, reach_ppm=self._overlap_reach_ppm
        )
        if isotopes is None or not self._joins_line_parts or kept.size == peak_mzs.size:
            return kept
        self.joined_lines, parts = await asyncio.to_thread(
            self._join_line_parts, np.sort(peak_mzs), resolution_function, isotopes
        )
        return np.sort(np.concatenate([kept, parts]))

    def _join_line_parts(
        self,
        peak_mzs: np.ndarray,
        resolution_function: Callable,
        isotopes: pd.DataFrame,
    ) -> tuple[list[tof_line_parts.JoinedLine], np.ndarray]:
        """The calibrant lines held as several of the candidate peaks.

        Synchronous: it reads the filestore, so it runs in a worker thread.

        :param peak_mzs: The candidate peaks' m/z, ascending, those that
            overlap included.
        :return: The lines, and the m/z of all their parts.
        """
        ions = self._ions_of_one_element(isotopes)
        if not ions:
            return [], np.empty(0)
        peak_data = self._peaks_to_match()
        rows = np.flatnonzero(np.isin(peak_data.mz.values, peak_mzs))
        mz = peak_data.mz.values[rows].astype(np.float64)
        tof = peak_data.tof.values[rows].astype(np.float64)
        lines = tof_line_parts.joined_lines(
            mz=mz,
            tof=tof,
            area=peak_data.sum_peak_areas.values[rows].astype(np.float64),
            snr=peak_data.signal_to_noise.values[rows].astype(np.float64),
            overlaps_with_next=self._overlaps_with_next(
                mz, resolution_function, self._overlap_reach_ppm
            ),
            ions=ions,
            window_ppm=self._search_window_ppm,
            tolerance_ppm=float(self.params.mz_error_tolerance)
            * calibration_config.TOF_SEARCH_TIGHT_SHARE,
            snr_threshold=float(self.params.snr_threshold),
        )
        parts = [line.tof for line in lines]
        return lines, mz[np.isin(tof, np.concatenate(parts))] if parts else np.empty(0)

    def _ions_of_one_element(
        self, isotopes: pd.DataFrame
    ) -> list[tuple[np.ndarray, np.ndarray]]:
        """The exact m/z and the abundance of the lines the fit can be made
        on, for each calibrant ion made of one element
        (``tof_line_parts.one_element``)."""
        offered = isotopes[
            isotopes.relative_abundance >= self.params.isotope_abundance_min
        ]
        return [
            (ion.mz.to_numpy(np.float64), ion.relative_abundance.to_numpy(np.float64))
            for _, ion in offered.groupby("target_ion_id")
            if tof_line_parts.one_element(ion.target_ion_formula.iloc[0])
        ]

    def _search_targets(self, target_isotopes_df: pd.DataFrame) -> pd.Series:
        """The lines the fit can be made on, those at the abundance floor or
        above: a minor line's wide window would only bring more peaks to
        read, for a line the fit never takes."""
        return target_isotopes_df.mz[
            target_isotopes_df.relative_abundance >= self.params.isotope_abundance_min
        ]

    def _match_isotopes(self, match_df: pd.DataFrame, peaks: dict) -> pd.DataFrame:
        """Match each line on the axis the most calibrant ions agree on.

        Each line at the abundance floor or above has as candidates the
        :data:`calibration_config.TOF_SEARCH_CANDIDATES` most intense peaks
        within a window of where the file's axis puts it. The consensus
        (``tof_calibrant_search``) finds the mode-0 axis on which the most
        ions have a candidate within the residual tolerance that no other
        line of the ion contradicts, then the most ions in all, and each line
        takes its most intense candidate within the tolerance of that axis,
        contradicted or not. A candidate is contradicted when another line
        of its ion should show beside it at the same ppm offset, at the S/N
        gate (``snr_threshold``) or above, and no peak the search was given
        is there within the residual tolerance. A line with no candidate on
        the axis, a line below the floor, and every line when there is no
        axis to be found (one ion, or none), is left unmatched, which ends in
        "Not enough calibration peaks" when too few are left.

        The consensus is looked for within
        :data:`calibration_config.TOF_SEARCH_NEAR_WINDOW_PPM` first, the
        largest drift seen, and the axis found there is taken when at least
        :data:`calibration_config.TOF_SEARCH_NEAR_MIN_IONS` ions agree on it,
        contradicted or not. Only when fewer do is it looked for within the
        search window, and the axis found there is taken only when it holds
        more ions no line contradicts: the wider the window, the more axes
        peaks that are no calibrant's agree on by chance, and one as far as
        the search window reaches has to hold more than the one nearer the
        file's axis. Both counts are the ones node version 3 took when no
        candidate is contradicted. Had the near window counted only the
        uncontradicted ions too, an axis of Br-, BrH2O- and a contradicted
        Br2- would not settle it, and an axis 400 ppm off, on three chance
        peaks, could win the wider one.

        The peak keeps its m/z on the file's axis, so ``match_mz_error`` and
        the record's pre-fit error still say how far that axis is off, and the
        acquisition-drift warning still reads it.

        :param match_df: The isotopes, with empty match columns.
        :param peaks: The candidate peaks' ``mz``, ``tof``, ``snr`` and
            ``intensity``, as arrays. The parts of a line the peak list holds
            as several (:meth:`_filter_overlapping_peaks`) are read as one.
        :return: The isotopes, with the match columns of each matched one set.
        """
        match_df = match_df.reset_index(drop=True)
        peaks = tof_line_parts.put_together(peaks, self.joined_lines)
        near_window = calibration_config.TOF_SEARCH_NEAR_WINDOW_PPM
        self.search = {
            "window_ppm": _finite_or_none(near_window),
            "n_lines": 0,
            "n_ions": 0,
        }
        offered = (
            match_df.relative_abundance >= self.params.isotope_abundance_min
        ).to_numpy()
        peak_mz = np.asarray(peaks["mz"], dtype=np.float64)
        peak_tof = np.asarray(peaks["tof"], dtype=np.float64)
        if not offered.any() or np.unique(peak_mz).size < 2:
            return match_df

        reference_p1 = float(np.polyfit(np.sqrt(peak_mz), peak_tof, 1)[0])
        tolerance = float(self.params.mz_error_tolerance)

        lines, ion, abundance = self._search_lines(match_df[offered])

        def consensus_within(window: float):
            return tof_calibrant_search.search(
                self._search_candidates(lines, ion, abundance, peaks, window),
                reference_p1=reference_p1,
                tolerance_ppm=tolerance,
                tight_ppm=tolerance * calibration_config.TOF_SEARCH_TIGHT_SHARE,
                p1_prior=calibration_config.TOF_SEARCH_P1_PRIOR,
            )

        consensus = consensus_within(near_window)
        near_ions = 0 if consensus is None else consensus.n_ions
        if near_ions < calibration_config.TOF_SEARCH_NEAR_MIN_IONS:
            near_uncontradicted = (
                0 if consensus is None else consensus.n_uncontradicted_ions
            )
            wider = consensus_within(self._search_window_ppm)
            if wider is not None and wider.n_uncontradicted_ions > near_uncontradicted:
                consensus = wider
                self.search["window_ppm"] = _finite_or_none(self._search_window_ppm)
        if consensus is None:
            return match_df
        self.search.update(n_lines=consensus.n_lines, n_ions=consensus.n_ions)

        peak_of_line = dict(zip(lines, consensus.peak.tolist()))
        peak_of_row = np.where(
            offered,
            match_df.mz.round(6).map(peak_of_line).fillna(-1).to_numpy(),
            -1,
        ).astype(int)
        hit = peak_of_row >= 0
        taken = peak_of_row[hit]
        for column, values in (
            ("sample_peak_mz", peak_mz),
            ("sample_peak_tof", peak_tof),
            ("sample_peak_snr", np.asarray(peaks["snr"], dtype=np.float64)),
            ("sample_peak_intensity", np.asarray(peaks["intensity"], np.float64)),
        ):
            match_df.loc[hit, column] = values[taken]
        return match_df

    @staticmethod
    def _search_lines(
        isotopes: pd.DataFrame,
    ) -> tuple[list[float], np.ndarray, np.ndarray]:
        """The lines the search looks for, the ion of each, and its abundance.

        A line is an exact m/z: two isotope rows of one m/z, an ion reached
        through two mechanisms, are one line, of the first of their ions.
        Two ions of one formula offer the same lines, so they count as one.

        :param isotopes: The isotopes at the abundance floor or above.
        :return: Each line's exact m/z rounded to 6 decimals, its ion as an
            index, and its relative abundance, that row's.
        """
        by_line = (
            pd.DataFrame(
                {
                    "line": isotopes.mz.round(6),
                    "key": isotopes.target_ion_id.astype(str),
                    "abundance": isotopes.relative_abundance.astype(np.float64),
                }
            )
            .sort_values(["line", "key"])
            .drop_duplicates("line")
        )
        return (
            by_line.line.tolist(),
            pd.factorize(by_line.key, sort=True)[0],
            by_line.abundance.to_numpy(),
        )

    def _search_candidates(
        self,
        lines: list[float],
        ion: np.ndarray,
        abundance: np.ndarray,
        peaks: dict,
        window: float,
    ) -> tof_calibrant_search.Candidates:
        """Each line's candidates: its most intense peaks within the window,
        each marked when the other lines of its ion contradict it.

        Candidates of equal intensity are ranked by their distance from the
        line, then by m/z. A candidate is weighed against every peak the
        search was given, not only the other lines' candidates, with the
        residual tolerance and the S/N gate those peaks passed.

        :param lines: The lines (:meth:`_search_lines`).
        :param ion: Each line's ion.
        :param abundance: Each line's relative abundance.
        :param window: How far from the line a candidate may sit on the
            file's axis, in ppm.
        """
        peak_mz = np.asarray(peaks["mz"], dtype=np.float64)
        intensity = np.nan_to_num(
            np.asarray(peaks["intensity"], dtype=np.float64), nan=0.0
        )
        size = calibration_config.TOF_SEARCH_CANDIDATES
        chosen = np.full((len(lines), size), -1, dtype=int)
        for row, line in enumerate(lines):
            distance = np.abs(peak_mz - line)
            near = np.flatnonzero(distance <= window * 1e-6 * line)
            ranked = near[np.lexsort((peak_mz[near], distance[near], -intensity[near]))]
            chosen[row, : min(size, ranked.size)] = ranked[:size]
        held = chosen >= 0
        take = np.where(held, chosen, 0)
        tof = np.asarray(peaks["tof"], dtype=np.float64)
        exact_mz = np.asarray(lines, dtype=np.float64)
        ion = np.asarray(ion, dtype=int)
        if self._marks_contradicted:
            contradicted = tof_calibrant_search.contradicted(
                exact_mz,
                ion,
                np.asarray(abundance, dtype=np.float64),
                candidate_mz=np.where(held, peak_mz[take], np.nan),
                candidate_snr=np.where(
                    held, np.asarray(peaks["snr"], dtype=np.float64)[take], np.nan
                ),
                peak_mz=peak_mz,
                tolerance_ppm=float(self.params.mz_error_tolerance),
                snr_threshold=float(self.params.snr_threshold),
            )
        else:
            contradicted = np.zeros(chosen.shape, dtype=bool)
        return tof_calibrant_search.Candidates(
            exact_mz=exact_mz,
            ion=ion,
            tof=np.where(held, tof[take], np.nan),
            intensity=np.where(held, intensity[take], np.nan),
            peak=chosen,
            contradicted=contradicted,
        )

    @property
    def _selection_mode(self) -> int:
        """The mode the calibrants are selected under."""
        return 0 if self.model is None else self.model

    @property
    def _minimum_calibration_points(self) -> int:
        return TOF_MINIMUM_CALIBRATION_POINTS[self._selection_mode]

    async def _resolve_calibration_isotopes(self) -> pd.DataFrame | None:
        """The collection's isotopes, each with the formula of its ion and
        whether its compound is an anchor a file need not hold.

        A TOF fit's record names the ion of every point it lists, and its
        kept-line share counts an optional anchor's lines only where the fit
        kept them (:meth:`_fitted_on`).
        """
        isotopes = await super()._resolve_calibration_isotopes()
        if isotopes is None:
            return None
        ions = await get_target_ions(
            target_collection_id=self.params.calibration_collection_id,
            ionization_mechanism_ids=self.params.ionization_mechanism_ids,
        )
        formulas = {
            ion["target_ion_id"]: ion["target_ion_formula"] for ion in ions["data"]
        }
        optional = {
            ion["target_ion_id"]: ion.get("target_compound_id")
            in self.optional_anchor_ids
            for ion in ions["data"]
        }
        return isotopes.assign(
            target_ion_formula=isotopes.target_ion_id.map(formulas),
            optional_anchor=isotopes.target_ion_id.map(optional)
            .fillna(False)
            .astype(bool),
        )

    def _fit_matches(
        self, matches_df: pd.DataFrame, mode: int | None = None
    ) -> tuple[dict, dict]:
        """Fit the m/z calibration model to the matched peaks using the tofwerk mz_calibrate function.

        :param mode: The Tofwerk mode to fit; the one the calibrants are
            selected under when None.
        """
        return mz_calibrate(
            matches_df["sample_peak_tof"],
            matches_df["sample_peak_mz"],
            matches_df["mz"],
            mode=self._selection_mode if mode is None else mode,
        )

    def _held_out_error(self, matches_df: pd.DataFrame, mode: int) -> float | None:
        """How well a model predicts calibrants it was not fitted on.

        The model is fitted on the lines of every calibrant ion but one, in
        turn, and read at the lines of the one left out. An ion is left out
        whole: the two lines of a bromide ion are 2 Th apart, and one left
        in would hold the axis where the other is read.

        :param matches_df: The calibrant lines, of at least
            :data:`TOF_MODE2_MIN_IONS` ions.
        :param mode: The Tofwerk mode.
        :return: The mean size of the errors, one per line, in ppm; None
            when a fit fails or puts a line at no mass.
        """
        errors = []
        for ion in matches_df.target_ion_id.unique():
            left_out = matches_df.target_ion_id == ion
            try:
                fit, _ = self._fit_matches(matches_df[~left_out], mode)
            except ValueError:
                return None
            with np.errstate(invalid="ignore"):
                post_dmz = self._evaluate_fit(matches_df[left_out], fit)["post_dmz"]
            errors.extend(abs(float(error)) for error in post_dmz)
        if not all(math.isfinite(error) for error in errors):
            return None
        return float(np.mean(errors))

    def _compare_models(self, retained: pd.DataFrame) -> list[dict] | None:
        """How well each model predicts the calibrants kept, for the record.

        Each model's error at the calibrants left out of its fit
        (:meth:`_held_out_error`), compared only on the lines of
        :data:`TOF_MODE2_MIN_IONS` ions or more. Mode 2 has no error where
        its fit to them all fails, or does not give every sample of the axis
        a mass: an offset p2 at or past the first sample leaves the samples
        before it with none, where mode 0 has one.

        :param retained: The calibrants kept.
        :return: Each model's mode and held-out error in ppm, mode 0 first,
            the error None where the model has none; None when there were
            too few calibrant ions to compare.
        """
        if retained.target_ion_id.nunique() < TOF_MODE2_MIN_IONS:
            return None
        try:
            mode2, _ = self._fit_matches(retained, mode=2)
        except ValueError:
            mode2 = None
        held_out = {0: self._held_out_error(retained, 0), 2: None}
        if mode2 is not None and _axis_starts_after_its_offset(mode2):
            held_out[2] = self._held_out_error(retained, 2)
        return [
            {"mode": mode, "held_out_ppm": _finite_or_none(error)}
            for mode, error in held_out.items()
        ]

    def _choose_model(
        self, fit: dict, retained: pd.DataFrame
    ) -> tuple[dict, pd.DataFrame, list[dict] | None]:
        """The node's model: mode 0's fit to the calibrants kept, for every file.

        Node versions 2 and 3 kept mode 2 where its held-out error was the
        lower by more than 0.5 ppm (MAS-181). The calibrants end far below
        the top of most axes, so that choice, made file by file, put files
        minutes apart on axes tens of ppm apart above them
        (:data:`TOF_CALIBRATION_NODE_VERSION`). Mode 2 is still compared,
        and the record keeps both errors (:meth:`_compare_models`): the
        evidence for a later rule per instrument. The calibration audit
        reproduces the records of versions 2 and 3 with their rule
        (``tof_calibration_audit.AuditCalibrationHandler``).

        :param fit: The mode-0 fit to the calibrants kept.
        :param retained: The calibrants kept, with their residuals under it.
        :return: The fit kept, the calibrants with their residuals under it,
            and each model's mode and held-out error in ppm for the record;
            None for the last when there were too few calibrants to compare.
        """
        return fit, retained, self._compare_models(retained)

    def _evaluate_fit(self, matches_df: pd.DataFrame, fit_result: dict) -> dict:
        """Evaluate the fit by calculating the calibrated m/z values and errors for each matched peak."""
        fit_mode = fit_result["mode"]
        fit_parameters = fit_result["par"]
        target_mzs = matches_df["mz"].to_numpy()
        observed_mzs = matches_df["sample_peak_mz"].to_numpy()
        observed_tofs = matches_df["sample_peak_tof"].to_numpy()
        calibrated_mzs = tof_to_mass(observed_tofs, fit_mode, fit_parameters)

        return {
            "mz": target_mzs,
            "new_mz": calibrated_mzs,
            "pre_dmz": 1e6 * (observed_mzs - target_mzs) / target_mzs,
            "post_dmz": 1e6 * (calibrated_mzs - target_mzs) / target_mzs,
        }

    def _total_ion_current(self) -> float:
        """The ion current a calibrant's peak area is a share of.

        A calibrant's area is the mean over the polarity's scans, so it is
        held against the mean TIC per scan of those scans
        (:meth:`_mean_tic_per_scan`). A TOF peak's area is its spectrum's
        ion rate summed over its bins times the sample interval in ns
        (``calculate_peak_area`` in ``mascope_signal.fitting``), so the TIC
        takes the interval on too and the share is a fraction of the ions.

        A method of its own so that a refit that only reads
        (``tof_calibration_audit``) can leave it out: on a Tofwerk file it
        reads every scan, and nothing in the fit depends on it.
        """
        tic = self._mean_tic_per_scan()
        # The interval the detector integrated the areas with. A file that
        # records None had its areas integrated in m/z instead, which no
        # interval turns into a sum over bins.
        sample_interval = m_io.read_props(self.filename).get(
            "sample_interval", DEFAULT_SAMPLE_INTERVAL_NS
        )
        return tic * (sample_interval or 1.0)

    @api_controller()
    async def fit(self):
        """Fit the m/z calibration for a TOF instrument."""
        await self._send_progress(0.25)

        if not await asyncio.to_thread(lambda: self._has_peaks):
            self.fit_result = None
            self.stats = None
            self.warning = "The sample file has no peaks."
            return

        target_isotopes_df = await self._resolve_calibration_isotopes()
        if target_isotopes_df is None:
            return

        tic = await asyncio.to_thread(self._total_ion_current)

        await self._send_progress(0.35)

        match_isotope_df, good_matches_df = await self._match_calibration_compounds(
            target_isotopes_df
        )

        n_relevant_isotopes = len(
            match_isotope_df[
                (
                    match_isotope_df.relative_abundance
                    >= self.params.isotope_abundance_min
                )
            ]
        )
        calibrant_signal_intensity = good_matches_df["sample_peak_intensity"]
        uncapped_mz = good_matches_df["mz"]
        good_matches_df, self.calibrant_cap = self._leave_out_bright_calibrants(
            good_matches_df.assign(
                calibrant_to_tic=calibrant_signal_intensity / tic,
            )
        )
        capped_mz = uncapped_mz[~uncapped_mz.isin(good_matches_df["mz"])]

        await self._send_progress(0.75)

        if (
            n_relevant_isotopes >= self._minimum_calibration_points
            and len(good_matches_df) >= self._minimum_calibration_points
        ):
            calibration_matches_df = good_matches_df.copy()
            initial_fit_result, _ = self._fit_matches(calibration_matches_df)
            zero_coefficient = any(coef == 0 for coef in initial_fit_result["par"])
            if zero_coefficient:
                self.fit_result = None
                self.stats = good_matches_df.to_dict("records")
                self.error = "Calibration failed"
                return

            self.fit_result, selected_matches_df = self._fit_retained_matches(
                calibration_matches_df,
            )
            if (
                self.fit_result is None
                or len(selected_matches_df) < self._minimum_calibration_points
            ):
                self.fit_result = None
                self.stats = selected_matches_df.to_dict("records")
                self.warning = (
                    "Not enough calibration peaks after residual filtering. "
                    f"At least {self._minimum_calibration_points} peaks are "
                    "required for a reliable calibration fit."
                )
                return

            if self.model is None:
                self.fit_result, selected_matches_df, self.model_comparison = (
                    self._choose_model(self.fit_result, selected_matches_df)
                )

            zero_coefficient = any(coef == 0 for coef in self.fit_result["par"])
            if zero_coefficient:
                self.fit_result = None
                self.stats = selected_matches_df.to_dict("records")
                self.error = "Calibration failed"
                return

            self.stats = selected_matches_df.to_dict("records")
            summary_row = self._get_summary_row(selected_matches_df)
            self.stats.append(summary_row)
            self.fitted_on = self._fitted_on(
                target_isotopes_df, good_matches_df, selected_matches_df, capped_mz
            )
            readings = await self.point_readings(good_matches_df, match_isotope_df)
            for point, reading in zip(self.fitted_on["points"], readings):
                point.update(reading)
            self.fitted_on["strong_peaks"] = await asyncio.to_thread(self._strong_peaks)

            isotopes_from_single_ion = (
                len(selected_matches_df.target_ion_id.unique()) == 1
            )
            mz_err_too_high = (
                abs(summary_row["calibration_mz_error"])
                > self.params.mz_error_tolerance
            )
            calibration_inaccurate = mz_err_too_high or isotopes_from_single_ion
            if calibration_inaccurate:
                self.warning = "Calibration inaccurate"

            await self._send_progress(0.95)
        else:
            self.fit_result = None
            self.stats = good_matches_df.to_dict("records")
            self.warning = "Not enough calibration peaks"

    def _fitted_on(
        self,
        isotopes: pd.DataFrame,
        candidates: pd.DataFrame,
        retained: pd.DataFrame,
        capped_mz: Iterable[float] = (),
    ) -> dict:
        """What the fit was made on, for its record's quality block.

        - ``points``: every line the fit chose its calibrants from, in the
          order of their peaks' m/z: its ion, its exact and observed m/z, its
          residual under the fit in ppm, its peak's S/N, and whether the fit
          kept it. A line the peak list holds as several peaks is one point,
          at the centre of its parts, and ``parts`` says how many they are
          (:meth:`_filter_overlapping_peaks`); any other point has no such
          key. The residual is the one the calibration audit reads
          (``tof_calibration_audit.ppm_error``): the fit's m/z at the peak's
          TOF index against the exact m/z. A line the search found no peak
          for within the tolerance of its axis, or the match filters turned
          down - below the abundance or the intensity floor - never reached
          the fit and is not listed, and neither is
          the second reading of a peak. The fit adds to each point what sits
          beside its peak, ``neighbour`` and ``c13_below``
          (:meth:`point_readings`).
        - ``missing``: every line ``n_lines`` counts that no point lists, by
          exact m/z: its ion, its exact m/z, and ``capped``, whether the
          brightness cap left it out (:func:`lines_missing`). The others
          never reached the fit: no peak, the match filters, or a peak
          another line's reading took. A record written before the key was
          says nothing of the lines it does not list.
        - ``span``: the exact m/z of the lowest and the highest line kept.
        - ``n_lines``: how many distinct lines the collection offered above
          the abundance floor, matched or not, which the quality bar holds
          the lines kept against (``TOF_MIN_KEPT_LINE_SHARE``). A line
          offered by two ions, or one ion through two mechanisms, is one. A
          line only optional anchors offer
          (``TargetCompoundInTargetCollection.optional_anchor``) counts only
          where the fit kept it: such an anchor is a site's background, and
          a file that does not hold it is held to the rest of the collection
          (decision MAS-1139). One a non-optional compound also offers counts
          as theirs.
        - ``n_optional_lines``: the optional anchors' lines left out of
          ``n_lines`` because the fit did not keep them.
        - ``collection``: the calibration collection, and a hash of the
          isotopes it offered (:func:`calibration_isotopes_sha256`), which
          tells one version of it from another.
        - ``model``: the Tofwerk mode fitted, and its equation; and the
          models compared, each with its error at the calibrants it was not
          fitted on (:meth:`_compare_models`), None where the fit kept too
          few calibrants to compare them. A record of node version 2 or 3
          also has ``min_gain_ppm``, the gain mode 2 then needed to be kept.
        - ``search``: how the calibrants were found (:meth:`_match_isotopes`):
          the window around where the file's axis put each line that the
          axis the search chose was found in, in ppm (``window_ppm``), and how
          many lines, and of how many ions, that axis found a peak for within
          the tolerance (``n_lines``, ``n_ions``).
        - ``node_version``: :data:`TOF_CALIBRATION_NODE_VERSION`.

        The fit adds ``strong_peaks``, how far the file's strong peaks reach
        (:meth:`_strong_peaks`).

        :param isotopes: The isotopes the collection offered the fit.
        :param candidates: The matches the fit chose from, one per peak in
            the order of the peaks' m/z (:meth:`_one_reading_per_peak`).
        :param retained: The matches it kept.
        :param capped_mz: The exact m/z of the matches the brightness cap
            left out (:meth:`_leave_out_bright_calibrants`).
        :return: The keys above, JSON-safe.
        """
        kept = set(retained["sample_peak_mz"])
        residuals = self._evaluate_fit(candidates, self.fit_result)["post_dmz"]
        parts = {line.centre_tof: line.tof.size for line in self.joined_lines}
        points = [
            {
                "ion": ion if isinstance(ion, str) else None,
                "target_mz": _finite_or_none(target),
                "observed_mz": _finite_or_none(observed),
                "residual_ppm": _finite_or_none(residual),
                "snr": _finite_or_none(snr),
                "retained": observed in kept,
                **({"parts": parts[tof]} if tof in parts else {}),
            }
            for ion, target, observed, tof, residual, snr in zip(
                candidates["target_ion_formula"],
                candidates["mz"],
                candidates["sample_peak_mz"],
                candidates["sample_peak_tof"],
                residuals,
                candidates["sample_peak_snr"],
            )
        ]
        mode = self.fit_result["mode"]
        n_lines, n_optional_lines = lines_held_to(
            isotopes, retained["mz"], self.params.isotope_abundance_min
        )
        return {
            "points": points,
            "missing": lines_missing(
                isotopes,
                candidates["mz"],
                capped_mz,
                self.params.isotope_abundance_min,
            ),
            "span": [
                _finite_or_none(retained["mz"].min()),
                _finite_or_none(retained["mz"].max()),
            ],
            "n_lines": n_lines,
            "n_optional_lines": n_optional_lines,
            "collection": {
                "id": self.params.calibration_collection_id,
                "isotopes_sha256": calibration_isotopes_sha256(isotopes),
            },
            "model": {
                "mode": mode,
                "equation": TOF_MODEL_EQUATIONS.get(mode),
                "compared": self.model_comparison,
            },
            "search": self.search,
            "node_version": TOF_CALIBRATION_NODE_VERSION,
        }

    async def point_readings(
        self, readings: pd.DataFrame, matches: pd.DataFrame | None
    ) -> list[dict]:
        """What sits beside each calibrant's peak: ``neighbour`` and
        ``c13_below`` (``calibrant_neighbours.point_readings``).

        Read off every peak of the fit's polarity the file keeps, before the
        S/N, dominance and overlap filters, at the width the instrument
        function gives. A peak's intensity is its stored sum of areas, one
        scale for the calibrant and the peaks beside it. A reading never
        fails the fit: where the file's peaks or its instrument function
        cannot be read, each reading is None, and the log says why.

        :param readings: The calibrant lines to read beside, with
            ``sample_peak_mz`` and ``target_ion_formula``.
        :param matches: Every line of the collection matched to a peak, with
            the same columns: the peaks whose carbon count is the
            collection's. None where nothing was matched.
        :return: One ``{neighbour, c13_below}`` per row of ``readings``.
        """
        if readings.empty:
            return []
        formulas = (
            readings["target_ion_formula"]
            if "target_ion_formula" in readings
            else pd.Series(None, index=readings.index, dtype=object)
        )
        try:
            resolution_function = await self._read_resolution_function()
            peaks = await asyncio.to_thread(self._polarity_peaks, matches)
        except Exception as error:  # noqa: BLE001 - a reading never fails a fit
            runtime.logger.warning(
                f"No neighbour readings for {self.filename}: "
                f"{type(error).__name__}: {error}"
            )
            return [{"neighbour": None, "c13_below": None}] * len(readings)
        return [
            calibrant_neighbours.point_readings(
                observed, formula, peaks, resolution_function
            )
            for observed, formula in zip(readings["sample_peak_mz"], formulas)
        ]

    async def _read_resolution_function(self) -> Callable:
        """The instrument's resolving power at an m/z, for the fit's polarity."""
        _, resolution_function = await read_instrument_functions(
            self.filename, polarity=self.params.polarity
        )
        return resolution_function

    def _polarity_peaks(
        self, matches: pd.DataFrame | None
    ) -> calibrant_neighbours.PolarityPeaks:
        """The file's peaks of the fit's polarity, among those the calibrants
        are looked for in (:meth:`_peaks_to_match`), each with the carbon
        count of the collection line matched to it. A calibrant line held as
        several peaks is one of them, so that its parts are not each other's
        neighbours (:meth:`_filter_overlapping_peaks`).

        Synchronous: it reads the filestore, so it runs in a worker thread.
        """
        peak_data = self._peaks_to_match()
        same = peak_data.polarity.values == self.params.polarity
        carbons = (
            ()
            if matches is None or matches.empty or "target_ion_formula" not in matches
            else zip(matches["sample_peak_mz"], matches["target_ion_formula"])
        )
        peaks = tof_line_parts.put_together(
            {
                "mz": peak_data.mz.values[same],
                "tof": peak_data.tof.values[same],
                "intensity": peak_data.sum_peak_areas.values[same],
            },
            self.joined_lines,
        )
        return calibrant_neighbours.PolarityPeaks(
            peaks["mz"], peaks["intensity"], carbons
        )

    def _strong_peaks(self) -> dict:
        """How far the file's strong peaks reach, for its record's quality block.

        The peaks of the fit's polarity with S/N at least
        ``calibration_config.TOF_STRONG_PEAK_SNR``, among those the fit's
        calibrants are looked for in (:meth:`_peaks_to_match`), on the axis
        the file carries before the fit. The quality bar holds their reach
        against the span of the lines the fit kept
        (``TOF_MAX_EXTRAPOLATION_SPANS``).

        Synchronous: it reads the filestore, so it runs in a worker thread.

        :return: ``span``, the m/z of the ``TOF_STRONG_PEAK_TAIL``-th lowest
            and highest strong peak, None where there are none; with fewer
            than twice that many, read nearer the ends, so that the lower end
            never lies above the higher.
            ``n_peaks``, how many there are; ``min_snr`` and ``tail``, the
            settings they were read with.
        """
        peak_data = self._peaks_to_match()
        min_snr = calibration_config.TOF_STRONG_PEAK_SNR
        tail = calibration_config.TOF_STRONG_PEAK_TAIL
        strong = (peak_data.polarity.values == self.params.polarity) & (
            peak_data.signal_to_noise.values >= min_snr
        )
        mzs = np.sort(peak_data.mz.values[strong])
        reach = min(tail, (mzs.size + 1) // 2)
        return {
            "span": (
                [_finite_or_none(mzs[reach - 1]), _finite_or_none(mzs[-reach])]
                if mzs.size
                else None
            ),
            "n_peaks": int(mzs.size),
            "min_snr": _finite_or_none(min_snr),
            "tail": tail,
        }

    async def apply(self, fit: dict):
        """Applies the m/z calibration fit to the sample file.
        NOTE: fit is passed externally since fit() and apply() used in different controllers
        and the instance of TofCalibrationHandler is not passed between them."""
        # Offloaded as one unit rather than per zarr call: the body recalibrates
        # several arrays, and a reader must not see signal.zarr on the new m/z
        # axis while peak_timeseries.zarr is still on the old one. Running it in
        # a thread is what makes that possible without blocking the loop, but a
        # thread is not on its own exclusive - see _guarded_apply for the lock
        # that keeps the recalibration one unit.
        return await asyncio.to_thread(self._guarded_apply, fit)

    def _apply_sync(self, fit: dict):
        """Synchronous body of :meth:`apply`. See there for why it is one unit."""
        fit_mode = fit["mode"]
        fit_parameters = fit["par"]

        nbr_samples = m_compute.get_sum_signal(self.filename).size
        tof = np.arange(nbr_samples)
        new_mz_axis = np.asarray(
            tof_to_mass(tof, fit_mode, fit_parameters),
            dtype=np.float64,
        )
        new_mz_range = new_mz_axis[0], new_mz_axis[-1]

        runtime.logger.info(f"Calibrating file: {self.filename}")
        sample_file_type = m_name.get_sample_file_type(self.filename)
        m_io.update_props(self.filename, {"range": new_mz_range, "mz_calibration": fit})
        if sample_file_type == "tof_zarr":
            m_io.update_zarr_array_coord(self.filename, "signal", "mz", new_mz_axis)

        # Update m/z axis for all sum signals
        sample_data_path = m_name.parse_path_from_item_filename(self.filename)
        sample_file_vars = m_io.get_file_data_vars(sample_data_path)
        for sum_signal_var in sample_file_vars:
            if sum_signal_var.startswith("sum_signal"):
                m_io.update_zarr_array_coord(
                    self.filename, sum_signal_var, "mz", new_mz_axis
                )

        # Only the lookup may legitimately be absent - a sample file with no
        # peaks yet. The write stays outside, so a genuine I/O failure there
        # propagates instead of being reported as "no peak_timeseries" while
        # the file is already flagged as calibrated.
        try:
            peak_tofs = m_io.load_coord(self.filename, "peak_timeseries", "tof")
        except FileNotFoundError:
            runtime.logger.warning(
                f"peak_timeseries not found in {self.filename}, "
                "thus their m/z coordinates were not updated."
            )
        else:
            new_peak_mz = tof_to_mass(peak_tofs, fit_mode, fit_parameters)
            m_io.update_zarr_array_coord(
                self.filename, "peak_timeseries", "mz", new_peak_mz
            )
        return new_mz_axis


class OrbiCalibrationHandler(BaseCalibrationHandler):
    _dominance_window_ppm = ORBI_DOMINANCE_WINDOW_PPM
    _dominance_ratio = ORBI_DOMINANCE_RATIO

    @property
    def _minimum_calibration_points(self) -> int:
        return ORBI_MINIMUM_CALIBRATION_POINTS

    def _fit_matches(self, matches_df: pd.DataFrame) -> tuple[dict, dict]:
        """Fit the m/z calibration model to the matched peaks using a one-point calibration approach."""
        target_mzs = matches_df["mz"].to_numpy()
        observed_mzs = matches_df["sample_peak_mz"].to_numpy()
        old_factor_scaling = np.median(target_mzs / observed_mzs)
        old_factor = self._get_old_factor()
        calibration_factor = old_factor * old_factor_scaling
        fit_result = {
            "mode": "one-point",
            "par": {
                "old_factor": old_factor,
                "old_factor_scaling": old_factor_scaling,
                "calibration_factor": calibration_factor,
            },
        }
        fit_stats = self._evaluate_fit(matches_df, fit_result)
        return fit_result, fit_stats

    def _evaluate_fit(self, matches_df: pd.DataFrame, fit_result: dict) -> dict:
        """Evaluate the fit by calculating the calibrated m/z values and errors
        for each matched peak based on the one-point calibration factor.
        """
        target_mzs = matches_df["mz"].to_numpy()
        observed_mzs = matches_df["sample_peak_mz"].to_numpy()
        old_factor_scaling = fit_result["par"]["old_factor_scaling"]
        calibrated_mzs = observed_mzs * old_factor_scaling

        return {
            "mz": target_mzs,
            "new_mz": calibrated_mzs,
            "pre_dmz": 1e6 * (observed_mzs - target_mzs) / target_mzs,
            "post_dmz": 1e6 * (calibrated_mzs - target_mzs) / target_mzs,
        }

    @api_controller()
    async def fit(self):
        """Fit the m/z calibration for an Orbitrap instrument."""
        await self._send_progress(0.25)

        if not await asyncio.to_thread(lambda: self._has_peaks):
            self.fit_result = None
            self.stats = None
            self.warning = "The sample file has no peaks."
            return

        target_isotopes_df = await self._resolve_calibration_isotopes()
        if target_isotopes_df is None:
            return

        streams = await asyncio.to_thread(self._polarity_streams)
        if streams is not None:
            await self._fit_per_stream(target_isotopes_df, streams)
            return

        match_isotope_df, good_matches_df = await self._match_calibration_compounds(
            target_isotopes_df
        )

        await self._send_progress(0.75)

        if good_matches_df.empty:
            self.warning = "No calibration peaks found"
            return

        tic = await asyncio.to_thread(self._mean_tic_per_scan)
        calibrant_signal_intensity = good_matches_df["sample_peak_intensity"]
        calibrant_to_tic = calibrant_signal_intensity / tic

        calibration_matches_df, self.calibrant_cap = self._leave_out_bright_calibrants(
            good_matches_df.copy().assign(calibrant_to_tic=calibrant_to_tic)
        )
        self.fit_result, calibration_df = self._fit_retained_matches(
            calibration_matches_df,
        )

        if self.fit_result is None or calibration_df.empty:
            self.fit_result = None
            self.stats = calibration_df.to_dict("records")
            if self.warning is None:
                self.warning = "No calibration peaks found after filtering."
            return

        calibration_inaccurate = np.all(
            np.abs(calibration_df["calibration_mz_error"])
            > self.params.mz_error_tolerance
        )
        if calibration_inaccurate:
            self.warning = "Calibration inaccurate"

        self.stats = calibration_df.to_dict("records")
        summary_row = self._get_summary_row(calibration_df)
        self.stats.append(summary_row)
        # On the m/z the instrument recorded: the peaks are on the factor
        # the file carries
        self.offset = offset_report(
            calibration_df["mz"],
            calibration_df["sample_peak_mz"] / self.fit_result["par"]["old_factor"],
        )

        await self._send_progress(0.95)

    async def apply(self, fit: dict):
        """Applies the m/z calibration fit to the sample file.
        M/z scales for existing signals and peaks are scaled based on a new calibration.
        A new calibration factor is stored for new sum signals and
        signals to be generated later.
        """
        # Offloaded as one unit, for the same reason as the TOF handler - and
        # the lock matters more here: this calibration is cumulative, so a
        # second apply admitted past the _is_calibration_already_applied guard
        # below would double-apply old_factor_scaling.
        return await asyncio.to_thread(self._guarded_apply, fit)

    def _apply_sync(self, fit: dict):
        """Synchronous body of :meth:`apply`. See there for why it is one unit."""
        stream_keys = self._store_stream_keys()
        if stream_keys:
            return self._apply_per_stream(fit, stream_keys)
        # A store detected whole is calibrated by one factor, the file's:
        # what a fit says of streams the store does not tell apart is not
        # recorded as if it had been applied.
        fit.pop(m_factor.STREAM_FACTORS, None)

        fit_parameters = fit["par"]
        old_factor_scaling = fit_parameters["old_factor_scaling"]
        if self._is_calibration_already_applied(fit):
            runtime.logger.info("Same calibration already applied; skipping.")
            return m_compute.get_sum_signal(self.filename).mz.values

        runtime.logger.info(f"Calibrating file: {self.filename}")

        # The full sum signal has to exist before the stores are rescaled, so it
        # is rescaled with them. One averaged after the loop would be put on the
        # calibration the properties still hold, the old one, and kept there. A
        # raw Orbitrap file caches it under the name of the reader that averaged
        # it, so a file processed before that reader has none yet.
        m_compute.get_sum_signal(self.filename)

        # Update m/z axis for all existing sum signals. Which way an apply
        # goes is the store's to say, and where a cached signal sits is the
        # record's: one that names streams is of a file calibrated stream by
        # stream, whose store has since been detected whole or is gone. Its
        # cached signals of one stream sit on that stream's factor, not the
        # file's, so each goes from its own to the file's new one - what
        # every stream reads by once the record written below names none.
        # A stitched one, and one that does not say whose it is, is removed
        # and made again when asked for, as an apply per stream does it.
        stored = m_io.read_props(self.filename)["mz_calibration"]
        named = (stored or {}).get(m_factor.STREAM_FACTORS) or {}
        new_file = float(fit_parameters["calibration_factor"])

        def to_the_files(stream: str | None) -> float | None:
            if stream is None:
                return None
            return new_file / m_factor.stream_factor(stored, stream)

        sample_data_path = m_name.parse_path_from_item_filename(self.filename)
        sample_file_vars = m_io.get_file_data_vars(sample_data_path)
        for var in sample_file_vars:
            if not var.startswith("sum_signal"):
                continue
            by = old_factor_scaling
            if named:
                by = self._cached_signal_scaling(var, to_the_files, old_factor_scaling)
            if by is None:
                m_io.remove_path(m_name.filename_to_zarr_path(self.filename, var))
                continue
            new_mz_axis = m_io.load_coord(self.filename, var, "mz") * by
            m_io.update_zarr_array_coord(self.filename, var, "mz", new_mz_axis)

        # Update m/z axis for signal and peak arrays if they exist
        sample_file_type = m_name.get_sample_file_type(self.filename)
        if sample_file_type == "orbi_zarr":
            new_signal_mz = (
                m_io.load_array(self.filename, "signal").mz.values * old_factor_scaling
            )
            m_io.update_zarr_array_coord(self.filename, "signal", "mz", new_signal_mz)
        # Only the lookup may legitimately be absent; see the Tof handler.
        try:
            peak_mz = m_io.load_coord(self.filename, "peak_timeseries", "mz")
        except FileNotFoundError:
            runtime.logger.warning(
                f"Peak_areas/heights not found in {self.filename}, "
                "thus their m/z coordinates were not updated."
            )
        else:
            m_io.update_zarr_array_coord(
                self.filename, "peak_timeseries", "mz", peak_mz * old_factor_scaling
            )

        # Remove excessive items
        fit["par"].pop("old_factor", None)
        fit["par"].pop("old_factor_scaling", None)
        # Update sample file properties. The full sum signal is asked for rather
        # than read by name, since its name depends on the reader.
        full_sum_signal_mz = m_compute.get_sum_signal(self.filename).mz.values
        new_mz_range = full_sum_signal_mz[0], full_sum_signal_mz[-1]
        m_io.update_props(self.filename, {"range": new_mz_range, "mz_calibration": fit})

        return full_sum_signal_mz

    def _store_stream_keys(self) -> list[str]:
        """The stream keys of a peak store detected per stream, else ``[]``.

        A file with no store, and one whose store carries only part of what
        a per-stream store does, answer ``[]``: neither has rows that can be
        moved stream by stream, and an apply is not where a damaged store is
        refused.
        """
        try:
            store = m_io.load_array(self.filename, "peak_timeseries")
            return m_compute.peak_store_streams(store)
        except (FileNotFoundError, ValueError):
            return []

    def _apply_per_stream(self, fit: dict, stream_keys: list[str]):
        """Apply a fit to a file whose peaks are detected per scan stream.

        Each stream goes to the factor the fit names for it, and a stream it
        does not name to the file's: a fit that names none - a reset, a fit
        made before the file's peaks were detected per stream - moves the
        whole file as one, which is what it says. How far a stream moves is
        read off the record the file holds, under the lock an apply holds,
        and not off the fit: its new factor over the one it has. An apply
        whose factors the file already has moves nothing.

        - The peak store's rows are placed each at what its stream
          recorded times the stream's new factor, and the axis put back in
          order where two streams' readings of one ion passed each other
          (``mascope_signal.peak.rows_set_apart``). From the reading, which
          the store keeps (``mascope_signal.compute.recorded_mz``), and not
          from where the row was: a row set apart once would carry that
          into every calibration after. A store written before the readings
          were kept is given them first.
        - The file's full sum signal, every scan pooled, goes by the file's
          factor, as it is read back by.
        - A cached signal of one stream goes by that stream's. A stitched
          one is removed and stitched again when asked for, its runs placed
          by the new factors; so is a signal that does not say whose it is,
          which is averaged again on the calibration the file then has.

        The record names the factor of each stream the fit named and the
        store holds, and nothing else of what the fit said of them: the
        quality block is where a stream's fit is described.
        """
        stored = m_io.read_props(self.filename)["mz_calibration"]
        old_file = m_factor.file_factor(stored)
        old = m_factor.stream_factors(stored, stream_keys)
        new_file = float(fit["par"]["calibration_factor"])
        named = fit.get(m_factor.STREAM_FACTORS) or {}
        named = {
            key: float(named[key]["calibration_factor"])
            for key in stream_keys
            if isinstance(named.get(key), dict)
            and named[key].get("calibration_factor") is not None
        }
        new = np.array([named.get(key, new_file) for key in stream_keys], dtype=float)

        if stored and old_file == new_file and np.array_equal(old, new):
            runtime.logger.info("Same calibration already applied; skipping.")
            return m_compute.get_sum_signal(self.filename).mz.values

        runtime.logger.info(f"Calibrating file per scan stream: {self.filename}")
        scaling = dict(zip(stream_keys, (new / old).tolist()))

        # The full sum signal has to exist before it is rescaled; see the
        # pooled apply.
        m_compute.get_sum_signal(self.filename)
        sample_data_path = m_name.parse_path_from_item_filename(self.filename)
        for var in m_io.get_file_data_vars(sample_data_path):
            if not var.startswith("sum_signal"):
                continue
            by = self._cached_signal_scaling(var, scaling.get, new_file / old_file)
            if by is None:
                m_io.remove_path(m_name.filename_to_zarr_path(self.filename, var))
                continue
            m_io.update_zarr_array_coord(
                self.filename, var, "mz", m_io.load_coord(self.filename, var, "mz") * by
            )

        store = m_io.load_array(self.filename, "peak_timeseries")
        recorded = m_compute.recorded_mz(store, stored)
        if m_compute.RECORDED_MZ not in store.variables:
            # Before any row moves: from here on a row's place is no longer
            # always its reading
            m_io.write_peak_variable(self.filename, m_compute.RECORDED_MZ, recorded)
        moved = recorded * new[store.stream.values]
        composite = (
            store.composite.values
            if "composite" in store.variables
            else np.ones(moved.shape, dtype=bool)
        )
        axis = rows_set_apart(moved, composite)
        gave_way = np.flatnonzero(composite & (axis != moved))
        if gave_way.size:
            # Two rows of a composite passed each other: across a boundary of
            # the map, or an ion of each polarity lying within the difference
            # of two factors. Said, because such a row is no longer where its
            # stream's calibration puts it.
            furthest = np.max(np.abs(axis[gave_way] / moved[gave_way] - 1.0)) * 1e6
            runtime.logger.info(
                f"Calibrating '{self.filename}' per scan stream set "
                f"{gave_way.size} peak(s) of its composites apart from a peak "
                f"of another stream, by up to {furthest:.3f} ppm."
            )
        m_io.update_zarr_array_coord(self.filename, "peak_timeseries", "mz", axis)

        fit["par"].pop("old_factor", None)
        fit["par"].pop("old_factor_scaling", None)
        fit.pop(m_factor.STREAM_FACTORS, None)
        if named:
            fit[m_factor.STREAM_FACTORS] = {
                key: {"calibration_factor": factor} for key, factor in named.items()
            }
        full_sum_signal_mz = m_compute.get_sum_signal(self.filename).mz.values
        new_mz_range = full_sum_signal_mz[0], full_sum_signal_mz[-1]
        m_io.update_props(self.filename, {"range": new_mz_range, "mz_calibration": fit})

        return full_sum_signal_mz

    def _cached_signal_scaling(
        self,
        var: str,
        stream_scaling: Callable[[str | None], float | None],
        file_scaling: float,
    ) -> float | None:
        """What an apply moves one cached sum signal's axis by, for a file
        whose streams carry factors of their own.

        :param var: The cached signal's variable name
        :param stream_scaling: How far the cached signal of a stream moves,
            asked by the key the signal names, None for one that names
            none; it answers None for a signal to remove
        :param file_scaling: How far the file's own factor moves
        :return: The scaling, or None for a signal to remove: a stitched
            one, and one ``stream_scaling`` has no answer for that is not
            the file's full signal
        """
        # The full signal carries no hash: "sum_signal" and the reader's suffix
        if not var.startswith("sum_signal_"):
            return file_scaling
        group = m_io.open_zarr_store(m_name.filename_to_zarr_path(self.filename, var))
        if "segment" in group:
            return None
        stream = dict(group["sum_signal"].attrs).get(m_compute.CACHED_STREAM_ATTR)
        return stream_scaling(stream)

    def _polarity_streams(self) -> dict | None:
        """The scan streams a fit of the sample's polarity goes by, or None.

        None for a store detected whole, which is fitted as one. For a store
        detected per stream, what the fit of each stream and the carrying of
        a factor between them need.

        The streams are the store's of the polarity, by what their keys
        say, and how far each reaches is its scan range. Not the peaks a
        load of the store keeps: a range that reads nothing but weak peaks
        is a stream of the file all the same, and left out it would be
        given no factor of its own to take from a neighbour - its signal
        and its rows would go by the file's. A key that states no range
        reaches as far as the stream's kept peaks do, and a stream with
        neither is left to the file's factor.

        :return: ``keys``, the store's stream keys; ``members``, the indexes
            of the polarity's streams; ``extents``, the m/z each reaches
            from and to; ``held``, how many peaks a load keeps of each; and
            ``overlaps``, the store's overlap readings
        :rtype: dict | None
        """
        keys = self._store_stream_keys()
        if not keys:
            return None
        store = m_io.load_peak_data(self.filename, composite=False)
        mz, stream = store.mz.values, store.stream.values
        filters = [parse_stream_key(key).scan_filter for key in keys]
        extents: dict[int, tuple[float, float]] = {}
        held: dict[int, int] = {}
        for index, scan_filter in enumerate(filters):
            own = mz[stream == index]
            polarity = scan_filter.polarity
            if polarity is None and own.size:
                # A key that does not say: what its peaks were detected as
                polarity = str(store.polarity.values[stream == index][0])
            if polarity != self.params.polarity:
                continue
            held[index] = int(own.size)
            if scan_filter.scan_ranges:
                extents[index] = (
                    float(min(lower for lower, _upper in scan_filter.scan_ranges)),
                    float(max(upper for _lower, upper in scan_filter.scan_ranges)),
                )
            elif own.size:
                extents[index] = (float(own.min()), float(own.max()))
        return {
            "keys": keys,
            "members": sorted(extents),
            "extents": extents,
            "held": held,
            "overlaps": store.attrs.get(m_stitch.STITCH_OVERLAPS_ATTR) or [],
        }

    async def _fit_per_stream(
        self, target_isotopes_df: pd.DataFrame, streams: dict
    ) -> None:
        """Fit a file whose peaks are detected per scan stream.

        Each stream of the polarity is fitted as a file is, on the
        calibrants found among its own peaks. A stream that yields a fit has
        its factor; the others take one from a stream that has
        (``mascope_signal.mz_factor.carry_across``), and :attr:`segments`
        says how each came by its own. With no stream fitted there is no
        fit, as for a file that holds no calibrant.

        The file's own factor, which a reading of the file as a whole goes
        by, is the median of what every calibrant kept asks for: its target
        over its m/z as the instrument recorded it. For a file of one stream
        that is the stream's.

        The statistics are the kept calibrants of every stream, each judged
        by its own stream's fit and naming its stream, under one summary.

        Each stream's calibrants are capped by their share of the stream's
        own ion current, and its block says what its cap did; the file's
        says how many lines the cap left out across the streams, and whether
        it was set aside in any. The offset is fitted over the kept
        calibrants of every stream pooled, on the m/z the instrument
        recorded: one narrow window can barely tell an offset from a factor.
        """
        keys, members = streams["keys"], streams["members"]
        # One read of the record for the whole fit: a stream's peaks are on
        # the factor it names for the stream, and the stream's fit says how
        # far from there.
        record = await asyncio.to_thread(
            lambda: m_io.read_props(self.filename)["mz_calibration"]
        )

        fitted: dict[int, dict] = {}
        notes: dict[int, str] = {}
        caps: dict[int, dict] = {}
        for index in members:
            key = keys[index]
            self.warning = None
            if not streams["held"][index]:
                # Nothing a load of the store keeps: no calibrant among it
                notes[index] = NO_CALIBRATION_PEAKS
                continue
            _, good_matches_df = await self._match_calibration_compounds(
                target_isotopes_df, stream=key
            )
            if good_matches_df.empty:
                notes[index] = NO_CALIBRATION_PEAKS
                continue
            # Against the ion current of the stream's own scans, which its
            # calibrants' intensities are averaged over: their mean, as the
            # intensities are. Against the file's, a narrow window's
            # calibrants would be measured by scans that are mostly other
            # streams'.
            _, tic_per_scan = await asyncio.to_thread(
                m_compute.get_tic_per_scan, self.filename, stream=key
            )
            tic_mean = float(np.mean(tic_per_scan))
            matches_df, caps[index] = self._leave_out_bright_calibrants(
                good_matches_df.copy().assign(
                    calibrant_to_tic=good_matches_df["sample_peak_intensity"]
                    / tic_mean,
                )
            )
            fit_result, calibration_df = self._fit_retained_matches(matches_df)
            if fit_result is None or calibration_df.empty:
                notes[index] = self.warning or NO_CALIBRATION_PEAKS
                continue
            old_factor = m_factor.stream_factor(record, key)
            fitted[index] = {
                "factor": float(old_factor * fit_result["par"]["old_factor_scaling"]),
                "old_factor": old_factor,
                "tic_mean": tic_mean,
                "tic_total": float(np.sum(tic_per_scan)),
                "rows": calibration_df.assign(
                    segment=index, segment_label=segment_label(key, keys)
                ),
            }
        self.warning = None
        if caps:
            self.calibrant_cap = {
                **next(iter(caps.values())),
                "n_excluded": sum(cap["n_excluded"] for cap in caps.values()),
                "fell_back": any(cap["fell_back"] for cap in caps.values()),
            }

        await self._send_progress(0.75)

        placed = m_factor.carry_across(
            {index: fit["factor"] for index, fit in fitted.items()},
            members,
            streams["overlaps"],
            streams["extents"],
        )
        if not placed:
            self.warning = _why_no_stream_was_fitted(
                {
                    segment_label(keys[index], keys): note
                    for index, note in notes.items()
                }
            )
            return

        calibration_df = pd.concat(
            [fitted[index]["rows"] for index in sorted(fitted)], ignore_index=True
        )
        asked = np.concatenate(
            [
                fit["old_factor"]
                * fit["rows"]["mz"].to_numpy()
                / fit["rows"]["sample_peak_mz"].to_numpy()
                for fit in fitted.values()
            ]
        )
        old_factor = m_factor.file_factor(record)
        calibration_factor = float(np.median(asked))
        self.fit_result = {
            "mode": "one-point",
            "par": {
                "old_factor": old_factor,
                "old_factor_scaling": calibration_factor / old_factor,
                "calibration_factor": calibration_factor,
            },
            m_factor.STREAM_FACTORS: {
                keys[index]: {"calibration_factor": placed[index]["calibration_factor"]}
                for index in members
            },
        }
        if np.all(
            np.abs(calibration_df["calibration_mz_error"])
            > self.params.mz_error_tolerance
        ):
            self.warning = "Calibration inaccurate"

        self.segments = []
        for index in members:
            entry = placed[index]
            quality = None
            if index in fitted:
                rows = fitted[index]["rows"]
                quality = fit_quality(
                    rows.to_dict("records") + [self._get_summary_row(rows)],
                    self.params,
                )
                quality["axis_correction_ppm"] = _finite_or_none(
                    (entry["calibration_factor"] - 1.0) * 1e6
                )
                quality["calibrant_cap"] = caps[index]
            self.segments.append(
                {
                    "index": index,
                    "key": keys[index],
                    "label": segment_label(keys[index], keys),
                    "source": entry["source"],
                    "origin": (
                        None
                        if entry["origin"] is None
                        else segment_label(keys[entry["origin"]], keys)
                    ),
                    "calibration_factor": entry["calibration_factor"],
                    "shift_ppm": _finite_or_none(entry["shift_ppm"]),
                    "shared_ions": entry["shared"],
                    "note": notes.get(index),
                    "quality": quality,
                }
            )

        self.stats = calibration_df.to_dict("records")
        summary = self._get_summary_row(calibration_df)
        # A row's share is of its own stream's ion current, so the rows of
        # several streams do not add up to a share of anything. The file's
        # is what its kept calibrants read over the ion current of the
        # streams they were kept in: each stream's share, weighed by the
        # stream's summed ion current, so a stream of more scans, or of more
        # ions in each, counts for more.
        summary["calibrant_to_tic"] = float(
            sum(
                fit["rows"]["calibrant_to_tic"].sum() * fit["tic_total"]
                for fit in fitted.values()
            )
            / sum(fit["tic_total"] for fit in fitted.values())
        )
        self.stats.append(summary)
        self.offset = offset_report(
            np.concatenate([fit["rows"]["mz"].to_numpy() for fit in fitted.values()]),
            np.concatenate(
                [
                    fit["rows"]["sample_peak_mz"].to_numpy() / fit["old_factor"]
                    for fit in fitted.values()
                ]
            ),
        )

        await self._send_progress(0.95)

    def _get_old_factor(self) -> float:
        """The factor the file carries, which the peaks of a file fitted as
        one are on. A fit that goes stream by stream takes each stream's own
        off the record (:meth:`_fit_per_stream`)."""
        props = m_io.read_props(self.filename)
        return m_factor.file_factor(props["mz_calibration"])

    def _is_calibration_already_applied(self, fit: dict) -> bool:
        """Check if the calibration has already been applied."""
        props = m_io.read_props(self.filename)
        existing_calibration = props["mz_calibration"]
        if (
            existing_calibration
            and existing_calibration["par"]["calibration_factor"]
            == fit["par"]["calibration_factor"]
        ):
            return True
        return False


#: What a fit says of a file, or of one scan stream of it, that holds no
#: calibrant.
NO_CALIBRATION_PEAKS = "No calibration peaks found"


def _why_no_stream_was_fitted(notes: dict[str, str]) -> str:
    """The reason a fit that goes stream by stream fitted none of them.

    Each stream says why it yielded no fit. Most hold no calibrant, which is
    what a file that holds none is told. A stream that held some and had
    them turned down says more, and that is the reason to answer: it is what
    the dialog shows, and what the pipeline records as why the file's
    calibration failed. One such reason is answered as a file's own would
    be; several, each with its stream.

    :param notes: Each stream's reason, by the stream's label
    :type notes: dict[str, str]
    :return: The warning of the fit
    :rtype: str
    """
    said = {
        label: note for label, note in notes.items() if note != NO_CALIBRATION_PEAKS
    }
    if not said:
        return NO_CALIBRATION_PEAKS
    if len(set(said.values())) == 1:
        return next(iter(said.values()))
    return "; ".join(f"{label}: {note}" for label, note in said.items())


def get_calibration_handler(
    filename: str,
    calibration_params: CalibrationFitParams | None,
    notification: UserNotification | None,
) -> BaseCalibrationHandler:
    instrument_type = m_name.get_instrument_type(filename)
    match instrument_type:
        case "tof":
            return TofCalibrationHandler(filename, calibration_params, notification)
        case "orbi":
            return OrbiCalibrationHandler(filename, calibration_params, notification)
        case _:
            raise ValueError(f"Unsupported instrument type: {instrument_type}")


def calibration_params_factory(filename: str, **kwargs) -> MzCalibrationParams:
    instrument_type = m_name.get_instrument_type(filename)
    match instrument_type:
        case "tof":
            return TofCalibrationParams(**kwargs)
        case "orbi":
            return OrbiCalibrationParams(**kwargs)
        case _:
            raise ValueError(f"Unknown instrument type: {instrument_type}")


def _finite_or_none(value) -> float | None:
    """Coerce to a JSON-safe float: None for non-numeric or non-finite values."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _axis_starts_after_its_offset(fit: dict) -> bool:
    """Whether a mode-2 fit gives every sample of the axis a mass.

    Mode 2 reads a sample index ``i`` at ``((i - p2) / p1) ** (1 / p3)``,
    which has no value below the offset p2: an axis from index 0 needs p2
    below it, a positive p1 and a positive p3. Mode 0 squares the same ratio
    instead, so it gives every index a mass, if a mirrored one below p2.
    """
    p1, p2, p3 = fit["par"]
    return p1 > 0 and p3 > 0 and p2 < 0


def lines_held_to(
    isotopes: pd.DataFrame, kept_mz: Iterable[float], abundance_min: float
) -> tuple[int, int]:
    """The lines a TOF fit's kept-line share holds it to, and the optional
    anchors' lines it leaves out (``n_lines`` and ``n_optional_lines`` of
    ``TofCalibrationHandler._fitted_on``).

    A line is an exact m/z to 6 decimals, above the abundance floor. A line
    a compound of the collection offers that is not an optional anchor
    always counts; a line only optional anchors offer counts where the fit
    kept it.

    :param isotopes: The isotopes the collection offered the fit, with
        ``mz``, ``relative_abundance`` and, where the collection marks any,
        ``optional_anchor``.
    :param kept_mz: The exact m/z of the lines the fit kept.
    :param abundance_min: The abundance floor.
    :return: The two counts.
    """
    offered, lines, optional = _offered_lines(isotopes, abundance_min)
    required = set(lines[~optional])
    optional_only = set(lines[optional]) - required
    kept = _line_set(kept_mz)
    return (
        len(required) + len(optional_only & kept),
        len(optional_only - kept),
    )


def lines_missing(
    isotopes: pd.DataFrame,
    listed_mz: Iterable[float],
    capped_mz: Iterable[float],
    abundance_min: float,
) -> list[dict]:
    """The lines a TOF fit is held to that its record lists no point for
    (``missing`` of ``TofCalibrationHandler._fitted_on``).

    A line :func:`lines_held_to` counts in ``n_lines`` and no point names:
    one the search found no peak for, one the match filters turned down, the
    second reading of a peak another line took, and one the brightness cap
    left out. An optional anchor's line counts only where the fit kept it,
    so it is never missing.

    :param isotopes: The isotopes the collection offered the fit, as for
        :func:`lines_held_to`, with ``target_ion_formula`` where known.
    :param listed_mz: The exact m/z of the lines the record lists as points.
    :param capped_mz: The exact m/z of the lines the brightness cap left out.
    :param abundance_min: The abundance floor.
    :return: One ``{ion, target_mz, capped}`` per line, by exact m/z: the
        line's ion (None where none is known), its exact m/z, and whether the
        cap left it out. The ion is the one a point of the line would name:
        of every ion offering the line, optional anchors' included, the one
        :meth:`TofCalibrationHandler._one_reading_per_peak` keeps, by the
        highest relative abundance, then the isotope formula and the ion id.
        So the trend, which keys a line by its ion, reads the files that
        matched a line and the files that missed it as one line.
    """
    offered, lines, optional = _offered_lines(isotopes, abundance_min)
    formulas = (
        offered["target_ion_formula"]
        if "target_ion_formula" in offered
        else pd.Series(None, index=offered.index, dtype=object)
    )
    rows = pd.DataFrame(
        {
            "line": lines,
            "mz": offered["mz"].astype(float),
            "relative_abundance": offered["relative_abundance"].astype(float),
            "ion": formulas.map(lambda ion: ion if isinstance(ion, str) else None),
        }
    )
    # The order _one_reading_per_peak keeps a peak's reading by. The m/z
    # error is left out: every ion of a line reads it at the same exact m/z.
    # The ion's formula breaks what is left of a tie where the isotope
    # formula and the ion id are not known.
    order = ["relative_abundance"]
    for column in ("target_isotope_formula", "target_ion_id"):
        if column in offered:
            rows[column] = offered[column]
            order.append(column)
    order.append("ion")
    named = (
        rows.sort_values(
            ["line", *order],
            ascending=[True, False, *[True] * (len(order) - 1)],
            na_position="last",
        )
        .drop_duplicates("line")
        .set_index("line")
    )
    required = sorted(set(lines[~optional]))
    listed = _line_set(listed_mz)
    capped = _line_set(capped_mz)
    return [
        {
            "ion": named.at[line, "ion"],
            "target_mz": _finite_or_none(named.at[line, "mz"]),
            "capped": line in capped,
        }
        for line in required
        if line not in listed
    ]


def _offered_lines(
    isotopes: pd.DataFrame, abundance_min: float
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """The isotopes above the abundance floor, each one's line (its exact m/z
    to 6 decimals) and whether only an optional anchor offers it."""
    offered = isotopes.loc[isotopes.relative_abundance >= abundance_min]
    optional = (
        offered["optional_anchor"].astype(bool)
        if "optional_anchor" in offered
        else pd.Series(False, index=offered.index)
    )
    return offered, offered["mz"].round(6), optional


def _line_set(mzs: Iterable[float]) -> set[float]:
    """Exact m/z rounded as the offered lines are, so a line is the same number."""
    return set(pd.Series(list(mzs), dtype=float).round(6))


def calibration_isotopes_sha256(isotopes: pd.DataFrame) -> str:
    """
    A hash of the isotopes a calibration collection offers a fit.

    Over what the fit reads of each isotope - its formula, exact m/z and
    relative abundance - and nothing a database makes up for itself, such as
    the ids or the order of the rows. So a collection's isotopes under one
    mode's mechanisms hash alike on every server, and an edit of the
    collection that changes what a fit is offered changes the hash. The m/z
    and the abundance count to 6 decimals, 0.02 ppm at 50 Th: a difference
    below that changes no fit. An isotope offered twice, by two ions of one
    formula, offers no more than once, and is hashed once.

    :param isotopes: The isotopes, with ``target_isotope_formula``, ``mz``
        and ``relative_abundance``.
    :return: The SHA-256 of them, in hex.
    """
    lines = sorted(
        {
            (str(formula), round(float(mz), 6), round(float(abundance), 6))
            for formula, mz, abundance in zip(
                isotopes["target_isotope_formula"],
                isotopes["mz"],
                isotopes["relative_abundance"],
            )
        }
    )
    payload = json.dumps(lines, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def axis_correction_ppm(fit: dict | None) -> float | None:
    """
    How far a fit puts the m/z axis from the acquisition axis, in ppm.

    Known for Orbitrap fits only: their ``calibration_factor`` is cumulative
    over every apply since the axis was last reset, so it measures the total
    correction regardless of what earlier fits did to the stored axis.

    :param fit: A fit dict as the handler returns it.
    :return: Signed correction in ppm, or None when the fit carries no factor.
    """
    par = (fit or {}).get("par")
    factor = par.get("calibration_factor") if isinstance(par, dict) else None
    if factor is None:
        return None
    return _finite_or_none((float(factor) - 1.0) * 1e6)


def offset_report(target_mz, recorded_mz) -> dict:
    """
    The offset an Orbitrap fit's calibrants carry beside its factor.

    The line ``ppm = factor_ppm + offset_mda * 1000 / mz`` fitted by least
    squares over the calibrants a fit kept, each line's error taken of the
    m/z the instrument recorded. A factor moves every line by the same ppm
    and an offset by the same mDa, which is more ppm at low m/z: set A of
    the assignment gate carries -0.11 to -0.14 mDa, which one factor cannot
    remove. The record stays a factor; the offset is reported for the
    quality block, not applied, until the axis' readers take a function of
    m/z (the axis-fingerprint project).

    With no offset, ``factor_ppm`` is the recorded axis' error, about the
    fit's ``axis_correction_ppm`` with the sign turned.

    Fitted only where the calibrants can tell the two terms apart:
    ``ORBI_OFFSET_MIN_LINES`` lines or more, spread so that ``1000 / mz``
    differs by ``ORBI_OFFSET_MIN_INVERSE_SPAN`` across them. Elsewhere both
    terms are None and ``reason`` says why.

    :param target_mz: Each kept calibrant's exact m/z.
    :param recorded_mz: The m/z the instrument recorded it at.
    :return: ``offset_mda`` and ``factor_ppm``, the offset's standard error
        (``offset_se_mda``, None on as many lines as terms), how many lines
        it was fitted on (``n_lines``), the exact m/z of the lowest and the
        highest (``span``), and ``reason``, None where the line was fitted.
    """
    target = np.asarray(target_mz, dtype=float)
    recorded = np.asarray(recorded_mz, dtype=float)
    finite = np.isfinite(target) & np.isfinite(recorded) & (target > 0)
    target, recorded = target[finite], recorded[finite]
    report = {
        "offset_mda": None,
        "factor_ppm": None,
        "offset_se_mda": None,
        "n_lines": int(target.size),
        "span": (
            [_finite_or_none(target.min()), _finite_or_none(target.max())]
            if target.size
            else None
        ),
        "reason": None,
    }
    min_lines = calibration_config.ORBI_OFFSET_MIN_LINES
    if target.size < min_lines:
        report["reason"] = (
            f"Fitted on {target.size} calibrant line"
            f"{'' if target.size == 1 else 's'}; an offset is told from a factor "
            f"on {min_lines} or more."
        )
        return report
    inverse = 1000.0 / target
    min_span = calibration_config.ORBI_OFFSET_MIN_INVERSE_SPAN
    if inverse.max() - inverse.min() < min_span:
        report["reason"] = (
            f"The calibrants span m/z {target.min():.2f} to {target.max():.2f}, "
            "too narrow to tell an offset from a factor (1000 / mz must "
            f"differ by {min_span:g} across them)."
        )
        return report
    ppm = 1e6 * (recorded - target) / target
    design = np.column_stack([np.ones(target.size), inverse])
    (factor_ppm, offset_mda), *_ = np.linalg.lstsq(design, ppm, rcond=None)
    dof = target.size - 2
    if dof > 0:
        residual = ppm - design @ np.array([factor_ppm, offset_mda])
        variance = float(residual @ residual) / dof
        covariance = variance * np.linalg.inv(design.T @ design)
        report["offset_se_mda"] = _finite_or_none(math.sqrt(covariance[1, 1]))
    report["offset_mda"] = _finite_or_none(offset_mda)
    report["factor_ppm"] = _finite_or_none(factor_ppm)
    return report


def fit_quality(
    stats: list[dict] | None, params: MzCalibrationParams | None
) -> dict | None:
    """
    Compact fit-quality summary derived from a handler's per-point stats.

    Stored inside the persisted ``sample_file.mz_calibration`` record so the
    quality of an applied fit (how many calibration points anchored it, and the
    mean absolute m/z error before and after, in ppm) stays inspectable after
    the fact without refitting. A sidelobe-anchored or single-point fit is
    visible here even though it applied without warnings.

    The handlers append an aggregate summary row (no ``mz`` key) after the
    per-point rows; stats lists without one (warning paths) yield point counts
    only. Values are coerced to JSON-safe floats: the record is stored in a
    JSON column, so numpy scalars and NaN must not leak through.

    :param stats: Handler ``stats`` list (per-point rows + summary row).
    :param params: Resolved calibration params the fit ran with.
    :return: Quality dict, or None when there are no stats at all.
    """
    if not stats:
        return None
    summary = stats[-1] if "mz" not in stats[-1] else None
    point_rows = stats[:-1] if summary is not None else stats
    ion_ids = {row.get("target_ion_id") for row in point_rows} - {None}
    return {
        "n_points": len(point_rows),
        "n_ions": len(ion_ids) if ion_ids else None,
        "pre_fit_mz_error_ppm": (
            _finite_or_none(summary.get("match_mz_error")) if summary else None
        ),
        "post_fit_mz_error_ppm": (
            _finite_or_none(summary.get("calibration_mz_error")) if summary else None
        ),
        "calibrant_to_tic": (
            _finite_or_none(summary.get("calibrant_to_tic")) if summary else None
        ),
        "mz_error_tolerance": (
            _finite_or_none(params.mz_error_tolerance) if params else None
        ),
        "refine_window": _finite_or_none(params.refine_window) if params else None,
    }


def calibration_quality_issues(quality: dict | None, filename: str) -> list[dict]:
    """
    Why a fit does not clear the quality bar for a ``verified`` record.

    A fit made stream by stream is judged as a whole, on every calibrant it
    kept, and each stream fitted on calibrants of its own is judged by the
    same bar on its own block: a stream's fit moves that stream's peaks, so
    one stream anchored to a wrong peak is a fault of the file's axis
    whatever the file's calibrants as a whole say. Such an issue names the
    stream, in its message and under ``segment``. A stream that took its
    factor from a neighbour has no fit to judge; how it came by the factor
    is in the block.

    With one stream fitted on calibrants of its own, the file's calibrants
    are that stream's, so an issue of the file that the stream has too is
    reported once, as the stream's.

    A stream fitted on too few calibrants to vouch for its own correction -
    one point, or isotopes of one ion - is vouched for by another stream of
    the file that can: one fitted on calibrants of several ions that clears
    the bar on its own, and whose correction lies within
    ``STREAM_CORROBORATION_PPM`` of the first's. The two then read the
    instrument's offset from the acquisition axis in two scan ranges, where
    a stream anchored to a wrong peak lands tens of ppm from the others.

    :param quality: The fit's ``quality`` block (see :func:`fit_quality`).
    :param filename: Sample filename, selects the instrument-class bounds.
    :return: One ``{"code", "message"}`` dict per criterion the file or a
        fitted stream fails, a stream's with its key under ``segment``; a
        criterion the file fails as its one fitted stream does comes once,
        as the stream's. Empty when the fit clears the bar.
    """
    issues = _quality_block_issues(quality, filename)
    fitted = [
        segment
        for segment in (quality or {}).get("segments") or []
        if segment.get("source") == m_factor.ANCHORS
    ]
    # The corrections of the streams whose own calibrants vouch for them
    vouching = [
        block["axis_correction_ppm"]
        for block in (segment.get("quality") for segment in fitted)
        if block
        and block.get("axis_correction_ppm") is not None
        and _corroborates_itself(block)
        and not _quality_block_issues(block, filename)
    ]
    limit = calibration_config.STREAM_CORROBORATION_PPM
    for segment in fitted:
        block = segment.get("quality")
        correction = (block or {}).get("axis_correction_ppm")
        vouched = correction is not None and any(
            abs(correction - other) <= limit for other in vouching
        )
        own = _quality_block_issues(block, filename, vouched=vouched)
        if len(fitted) == 1:
            # The file's block is then over this stream's rows alone, so
            # what both say is said where the stream is named
            issues = [issue for issue in issues if issue not in own]
        for issue in own:
            issues.append(
                {
                    "code": issue["code"],
                    "message": f"{segment.get('label')}: {issue['message']}",
                    "segment": segment.get("key"),
                }
            )
    return issues


def _corroborates_itself(quality: dict) -> bool:
    """
    Whether a fit's own calibrants check each other: two points or more,
    from different ions. One point zeroes its own residual, and one ion's
    isotopes agree whatever peak they sit on. An unrecorded ion count is
    not taken as corroboration.

    :param quality: A fit's ``quality`` block (see :func:`fit_quality`).
    :return: True when the points come from at least
        ``MIN_VERIFIED_CALIBRATION_IONS`` ions.
    """
    n_ions = quality.get("n_ions")
    return (
        (quality.get("n_points") or 0) >= 2
        and n_ions is not None
        and n_ions >= calibration_config.MIN_VERIFIED_CALIBRATION_IONS
    )


def _quality_block_issues(
    quality: dict | None, filename: str, vouched: bool = False
) -> list[dict]:
    """
    Why one fit's quality block does not clear the bar.

    The bar (``calibration_config``) is the fit's mean post-fit residual
    against an instrument-class bound; for a fit on one point, or on two
    isotopes of one ion, how far it moved the axis; for one on three or more,
    how many ions the points came from (:func:`_point_issues`); for a TOF
    fit, in place of those two, how many points and ions it kept for its
    model (:func:`_tof_point_issues`), the share of its collection's lines
    it kept, and how far past its calibrants the file's strong peaks reach
    (:func:`extrapolation_issues`); and, where a bound is set, the
    calibrants' share of the TIC. A fit with no quality
    block cannot be judged and is reported as such rather than let through.

    A value the block does not carry (``n_ions`` or ``n_lines`` on records
    written before it was added) is not held against the fit.

    :param quality: The fit's ``quality`` block (see :func:`fit_quality`).
    :param filename: Sample filename, selects the instrument-class bounds.
    :param vouched: Whether another stream of the file vouches for the
        correction this block makes (see :func:`calibration_quality_issues`),
        which corroborates a fit its own points cannot.
    :return: One ``{"code", "message"}`` dict per failed criterion; empty when
        the fit clears the bar.
    """
    if not quality:
        return [
            {
                "code": "no_quality",
                "message": "No fit statistics recorded, so the fit cannot be judged.",
            }
        ]
    tof = m_name.get_instrument_type(filename) == "tof"
    max_residual = (
        calibration_config.TOF_MAX_POST_FIT_MZ_ERROR_PPM
        if tof
        else calibration_config.ORBI_MAX_POST_FIT_MZ_ERROR_PPM
    )
    min_calibrant_to_tic = (
        calibration_config.TOF_MIN_CALIBRANT_TO_TIC
        if tof
        else calibration_config.ORBI_MIN_CALIBRANT_TO_TIC
    )
    issues = []

    residual = quality.get("post_fit_mz_error_ppm")
    if residual is None:
        issues.append(
            {
                "code": "residual_unknown",
                "message": "The post-calibration m/z error was not recorded.",
            }
        )
    elif abs(residual) > max_residual:
        issues.append(
            {
                "code": "residual",
                "message": (
                    f"Mean m/z error after calibration is {abs(residual):.2f} ppm "
                    f"(limit {max_residual:g} ppm)."
                ),
            }
        )

    n_points = quality.get("n_points") or 0
    if tof:
        issues.extend(_tof_point_issues(quality))
    else:
        issues.extend(_point_issues(quality, vouched))

    # A TOF fit kept on a few of its collection's lines is likelier fitted
    # on neighbours of them than on the calibrants: see
    # TOF_MIN_KEPT_LINE_SHARE
    n_lines = quality.get("n_lines")
    min_line_share = calibration_config.TOF_MIN_KEPT_LINE_SHARE
    if (
        tof
        and min_line_share is not None
        and n_points > 0
        and n_lines
        and n_points / n_lines < min_line_share
    ):
        n_optional_lines = quality.get("n_optional_lines") or 0
        besides = (
            f", not counting {n_optional_lines} line"
            f"{'' if n_optional_lines == 1 else 's'} of optional anchors the "
            "fit did not keep"
            if n_optional_lines
            else ""
        )
        issues.append(
            {
                "code": "lines",
                "message": (
                    f"Fitted on {n_points} of the {n_lines} lines of the "
                    f"calibration collection{besides} (at least "
                    f"{min_line_share:.0%} needed): a fit on so few of them "
                    "may be on peaks beside the calibrants."
                ),
            }
        )

    if tof:
        issues.extend(extrapolation_issues(quality))

    calibrant_to_tic = quality.get("calibrant_to_tic")
    if (
        min_calibrant_to_tic is not None
        and calibrant_to_tic is not None
        and calibrant_to_tic < min_calibrant_to_tic
    ):
        issues.append(
            {
                "code": "signal",
                "message": (
                    f"Calibrants carry {calibrant_to_tic:.3%} of the total ion "
                    f"current (at least {min_calibrant_to_tic:.2%} needed)."
                ),
            }
        )
    return issues


def _point_issues(quality: dict, vouched: bool = False) -> list[dict]:
    """
    Whether a fit other than a TOF's kept enough calibrants, from enough ions.

    A fit on fewer than ``MIN_VERIFIED_CALIBRATION_POINTS`` that nothing
    corroborates - one point, or isotopes of one ion, with no other stream
    of the file vouching for it - is trusted only with a correction of at
    most ``LOW_POINT_MAX_AXIS_CORRECTION_PPM``; one on that many or more
    must draw them from ``MIN_VERIFIED_CALIBRATION_IONS`` ions.

    :param quality: The fit's ``quality`` block (see :func:`fit_quality`).
    :param vouched: Whether another stream of the file vouches for the
        correction (see :func:`calibration_quality_issues`).
    :return: A ``points`` or an ``ions`` issue, or none.
    """
    issues = []
    n_points = quality.get("n_points") or 0
    n_ions = quality.get("n_ions")
    min_points = calibration_config.MIN_VERIFIED_CALIBRATION_POINTS
    min_ions = calibration_config.MIN_VERIFIED_CALIBRATION_IONS
    max_shift = calibration_config.LOW_POINT_MAX_AXIS_CORRECTION_PPM
    # Below min_points, a fit is corroborated only when its points come from
    # different ions, or when another stream of the file vouches for it
    corroborated = vouched or _corroborates_itself(quality)
    # How far the fit puts the axis from the acquisition axis. The pre-fit
    # error measures that only on a file no fit has moved yet: an Orbitrap
    # apply rescales the stored axis in place, so a refit of a file a wrong
    # fit displaced sees that fit's peak on its target and a pre-fit error
    # near zero. The Orbitrap fit's cumulative factor is the correction from
    # the acquisition axis whatever came before (see axis_correction_ppm), so
    # it is used where recorded.
    shift_ppm = quality.get("axis_correction_ppm")
    if shift_ppm is None:
        shift_ppm = quality.get("pre_fit_mz_error_ppm")
    points = f"{n_points} calibration point{'' if n_points == 1 else 's'}"
    if n_points > 1 and n_ions == 1:
        points += " from a single ion"
    if n_points == 0:
        issues.append({"code": "points", "message": "Fitted on no calibration points."})
    elif (
        n_points < min_points
        and not corroborated
        and (shift_ppm is None or abs(shift_ppm) > max_shift)
    ):
        shift = (
            "an unrecorded amount" if shift_ppm is None else f"{abs(shift_ppm):.2f} ppm"
        )
        issues.append(
            {
                "code": "points",
                "message": (
                    f"Fitted on {points} but moves the m/z axis {shift} from "
                    "the acquisition axis; a fit nothing corroborates is "
                    f"trusted with a correction of at most {max_shift:g} ppm."
                ),
            }
        )

    if (
        n_points >= min_points
        and n_ions is not None
        and n_ions < min_ions
        and not vouched
    ):
        issues.append(
            {
                "code": "ions",
                "message": (
                    f"All calibration points come from {n_ions} ion"
                    f"{'' if n_ions == 1 else 's'} (at least {min_ions} needed)."
                ),
            }
        )
    return issues


#: How a TOF fit's quality issues name its model, by Tofwerk mode
_TOF_MODEL_NAMES = {0: "the square-root model", 2: "the three-parameter model"}


def tof_fit_mode(quality: dict) -> int:
    """
    The Tofwerk mode a TOF fit's record says it fitted.

    Its ``model`` names it from node version 2 on; a record without one was
    fitted in mode 0, the one model the node fitted before it compared two.

    :param quality: A TOF fit's ``quality`` block (see :func:`fit_quality`).
    :return: The mode.
    """
    model = quality.get("model")
    mode = model.get("mode") if isinstance(model, dict) else None
    return mode if isinstance(mode, int) else 0


def _tof_point_issues(quality: dict) -> list[dict]:
    """
    Whether a TOF fit kept enough calibrants, from enough ions, for its model.

    A model passes through as many points as it has parameters, whatever
    peaks they sit on, and on a TOF a calibrant's place on the axis is its
    ion. So the fit must keep a point more than its model has parameters
    (``TOF_MIN_VERIFIED_CALIBRATION_POINTS``) and draw its points from as
    many ions (``TOF_MIN_VERIFIED_CALIBRATION_IONS``), by the model it
    fitted (:func:`tof_fit_mode`); a mode neither lists is held to the
    larger of each. No correction makes up for too few: the node never fits
    a TOF on fewer points than its model needs, so a record that has fewer
    was not made by it. An ion count the block does not carry is not held
    against it. A TOF file is fitted whole, never stream by stream, so no
    other stream vouches for its fit.

    :param quality: A TOF fit's ``quality`` block (see :func:`fit_quality`).
    :return: A ``points`` or an ``ions`` issue, or none.
    """
    mode = tof_fit_mode(quality)
    model = _TOF_MODEL_NAMES.get(mode, f"Tofwerk mode {mode}")
    by_points = calibration_config.TOF_MIN_VERIFIED_CALIBRATION_POINTS
    by_ions = calibration_config.TOF_MIN_VERIFIED_CALIBRATION_IONS
    min_points = by_points.get(mode, max(by_points.values()))
    min_ions = by_ions.get(mode, max(by_ions.values()))
    n_points = quality.get("n_points") or 0
    n_ions = quality.get("n_ions")
    if n_points == 0:
        return [{"code": "points", "message": "Fitted on no calibration points."}]
    if n_points < min_points:
        return [
            {
                "code": "points",
                "message": (
                    f"Fitted on {n_points} calibration point"
                    f"{'' if n_points == 1 else 's'} in {model}, which needs at "
                    f"least {min_points}: one more than its parameters, so that "
                    "the points check each other."
                ),
            }
        ]
    if n_ions is not None and n_ions < min_ions:
        return [
            {
                "code": "ions",
                "message": (
                    f"All calibration points come from {n_ions} ion"
                    f"{'' if n_ions == 1 else 's'} (at least {min_ions} needed "
                    f"in {model})."
                ),
            }
        ]
    return []


def extrapolation_issues(quality: dict) -> list[dict]:
    """
    Whether a TOF fit leaves the file's strong peaks on an extrapolated axis.

    The fit is held between the lines it kept (``span``); past them its axis
    is extrapolated, and the further past, the worse: TOF H's set on 41-148
    Th read -10 to -21 ppm above 160 Th with a post-fit error of 3-5 ppm. The
    issue is raised when the file's strong peaks (``strong_peaks``) reach
    further beyond the span than ``TOF_MAX_EXTRAPOLATION_SPANS`` times its
    width, at either end, measured in sqrt(m/z), which the TOF index is
    linear in. A record without either span, from before they were kept, is
    not judged on it.

    :param quality: A TOF fit's ``quality`` block (see :func:`fit_quality`).
    :return: One ``extrapolated`` issue naming both spans, or none.
    """
    limit = calibration_config.TOF_MAX_EXTRAPOLATION_SPANS
    span = quality.get("span")
    reach = (quality.get("strong_peaks") or {}).get("span")
    if limit is None or not is_span(span) or not is_span(reach):
        return []
    low, high = span
    width = math.sqrt(high) - math.sqrt(low)
    past = []
    if math.sqrt(low) - math.sqrt(reach[0]) > limit * width:
        past.append(f"from {reach[0]:.0f} Th")
    if math.sqrt(reach[1]) - math.sqrt(high) > limit * width:
        past.append(f"to {reach[1]:.0f} Th")
    if not past:
        return []
    return [
        {
            "code": "extrapolated",
            "message": (
                f"Calibrated on {low:.0f}\u2013{high:.0f} Th; peaks "
                f"{' and '.join(past)} are extrapolated."
            ),
        }
    ]


def is_span(span) -> bool:
    """Whether a recorded span is two positive m/z, the lower first."""
    return (
        isinstance(span, list | tuple)
        and len(span) == 2
        and all(isinstance(mz, int | float) and mz > 0 for mz in span)
        and span[0] <= span[1]
    )
