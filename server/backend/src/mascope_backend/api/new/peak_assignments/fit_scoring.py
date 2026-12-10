"""Stage A's ions scored by their fit, and the isotopologue labels they carry.

An isotopologue formula fitted to its column and the ``M+n`` label of a line
(:func:`fit_isotope_formula`, ``_isotope_offset_label``); the ions another
pass has claimed, dropped before the fit (:func:`drop_ions_claimed_elsewhere`);
the line model's height test (:func:`line_heights_within`); and each ion's fit
score, on Stage A's frame and on any gated frame
(:func:`score_ions_by_fit`, :func:`score_frame_at`).

Split from ``engine``, which re-exports its public names, so
``from ...engine import score_ions_by_fit`` keeps working. Of its six modules
this one imports ``row_sources`` and ``run_snapshot``.
"""

from collections.abc import Collection

import numpy as np
import pandas as pd

from mascope_backend.api.controllers.match.lib.match_score_v2 import ion_scores_v2
from mascope_backend.api.controllers.target.lib.compute.target_ions_compute import (
    fit_isotope_names,
)
from mascope_backend.api.new.peak_assignments.monoisotopic import monoisotopic_row
from mascope_backend.api.new.peak_assignments.row_sources import _str_or_none
from mascope_backend.api.new.peak_assignments.run_snapshot import sample_mass_accuracy
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.line_model import within_intensity_window
from mascope_tools.composition.mass_accuracy import ReagentOffset
from mascope_tools.composition.measurement_model import MeasurementModel


#: Width of ``peak_assignment.isotope_formula``.
ISOTOPE_FORMULA_LENGTH = 256


def fit_isotope_formula(value) -> str | None:
    """An isotopologue formula that fits its column, or None.

    At a low resolution one peak merges many isotopologues, and the isotope
    generator names every one of them, separated by ``/``. For a large ion that
    carries bromine or nitrogen the names run past the column, and a single row
    too long fails the insert of the whole run. The column is a label the
    inspector renders, not a record of every contributor, so whole names are
    kept from the front and the rest are dropped (:func:`fit_isotope_names`,
    which the generator fits its own column with). The label carries no
    abundances, so the front - the lightest names - is what is kept.
    """
    text = _str_or_none(value)
    if text is None:
        return None
    return fit_isotope_names(text.split("/"), ISOTOPE_FORMULA_LENGTH)


def _isotope_offset_label(iso_mz: float, main_mz: float | None) -> str | None:
    """Label an isotopologue by its nominal mass offset from the ion's M0, the
    monoisotopic isotopologue: ``M+1``, ``M+2`` ... and, for an element whose
    most abundant isotope is not its lightest (iron), ``M-2``."""
    if main_mz is None or not np.isfinite(main_mz):
        return None
    offset = int(round(iso_mz - main_mz))
    if offset == 0:
        return "M0"
    return f"M+{offset}" if offset > 0 else f"M{offset}"


# Columns the ion-level fit score needs on the isotope frame. Absent (e.g. a lighter
# match path) -> the fit scoring is skipped and the per-isotopologue score stands.
_FIT_SCORE_COLS = frozenset(
    {"target_ion_id", "relative_abundance", "match_mz_error", "sample_peak_intensity"}
)


def drop_ions_claimed_elsewhere(
    match_isotope_df: pd.DataFrame,
    claimed_peak_ids: set[str],
    *,
    ion_ids: Collection[str] | None = None,
) -> pd.DataFrame:
    """Remove target ions whose peaks another pass has already claimed.

    Dropping the matched ROWS is not enough, and the difference is what this
    function exists for. An ion is inverted as a family - one M0 and its
    isotopologue children, the children naming the M0 as their owner - so
    removing only the row that landed on the claimed peak leaves the children
    behind with nothing to belong to: the lightest of them is read as the
    ion's M0, and the ledger carries an isotopologue family whose ion is not
    in it.

    So the whole ion goes when its monoisotopic peak is claimed: an ion whose M0
    is the reagent has the reagent's isotopologues, not its own. Any straggler
    row that landed on a claimed peak goes too, which keeps the ledger's one row
    per peak whichever part of the family the claim caught.

    :param match_isotope_df: The gated, scored isotope frame.
    :param claimed_peak_ids: Peaks another pass owns.
    :param ion_ids: The ions the drop applies to, every other ion's rows kept
        as they are; None applies it to every ion. The seeded scoring drops
        only the ions a sample's lists hold before its gating, as Stage A
        drops its own (``seeded_scoring.score_seeds``).
    :return: The frame without those ions.
    """
    if match_isotope_df.empty or not claimed_peak_ids:
        return match_isotope_df
    if not {"target_ion_id", "sample_peak_id"} <= set(match_isotope_df.columns):
        return match_isotope_df
    scope = None if ion_ids is None else {str(ion_id) for ion_id in ion_ids}
    # An ion's monoisotopic row is one of its rows, so only an ion with a row
    # on a claimed peak can be claimed: the others are not grouped at all,
    # which on a known set the reference lists swell is most of them
    # (MAS-1274).
    on_claimed = (
        match_isotope_df["sample_peak_id"]
        .map(lambda peak: str(peak or ""))
        .isin(claimed_peak_ids)
    )
    touched = match_isotope_df["target_ion_id"].isin(
        match_isotope_df.loc[on_claimed, "target_ion_id"]
    )
    claimed_ions = {
        ion_id
        for ion_id, group in match_isotope_df[touched].groupby(
            "target_ion_id", sort=False
        )
        if (scope is None or str(ion_id) in scope)
        and str(monoisotopic_row(group).get("sample_peak_id") or "") in claimed_peak_ids
    }
    keep = ~match_isotope_df["sample_peak_id"].isin(claimed_peak_ids)
    if scope is not None:
        keep |= ~match_isotope_df["target_ion_id"].astype(str).isin(scope)
    if claimed_ions:
        keep &= ~match_isotope_df["target_ion_id"].isin(claimed_ions)
    return match_isotope_df[keep]


def line_heights_within(
    match_isotope_df: pd.DataFrame,
    envelope_tolerance: EnvelopeTolerance | None = None,
) -> np.ndarray:
    """Per row, whether the line's height passes the line model's height test.

    The one matcher's height test (``line_model.within_intensity_window``), the
    one the finder admits a search candidate's lines by, read off a match
    frame: each line's ``match_abundance_error`` against its ion's main line,
    at its expected signal-to-noise, the main line's times the line's
    predicted share of it, at the run's fitted tolerance. A line the match
    pass read scan by scan (``ratio_scan_count``, an Orbitrap line read over
    the scans holding it and its main line) is read by its presence, so the
    window does not open below the share for it. Stage A and the seeded
    re-score gate their lines by it in place of the match parameters' fixed
    ratio tolerance (``apply_match_params(..., heights_within=...)``), so a
    line is the ion's on the same test wherever the run reads it (MAS-977).

    Positional, as a frame that has been through a gate and a scorer can carry
    a duplicated index. A row without an error is not within.

    :param match_isotope_df: A match frame (``target_ion_id``,
        ``relative_abundance``, ``match_abundance_error``, and
        ``signal_to_noise`` and ``ratio_scan_count`` where it has them).
    :param envelope_tolerance: The run's fitted tolerance, or None for today's.
    :return: A boolean per row.
    """
    if match_isotope_df.empty:
        return np.zeros(0, dtype=bool)
    codes, _ = pd.factorize(match_isotope_df["target_ion_id"], use_na_sentinel=False)
    abundance = pd.to_numeric(
        match_isotope_df["relative_abundance"], errors="coerce"
    ).to_numpy(float)
    error = pd.to_numeric(
        match_isotope_df["match_abundance_error"], errors="coerce"
    ).to_numpy(float)
    snr = (
        pd.to_numeric(match_isotope_df["signal_to_noise"], errors="coerce").to_numpy(
            float
        )
        if "signal_to_noise" in match_isotope_df
        else np.full(len(match_isotope_df), np.nan)
    )
    # Each ion's main line: its most abundant, the first of them on a tie, the
    # line the match pass read every other one against.
    order = np.lexsort(
        (np.arange(codes.size), -np.nan_to_num(abundance, nan=-np.inf), codes)
    )
    first = np.ones(codes.size, dtype=bool)
    first[1:] = codes[order][1:] != codes[order][:-1]
    main = np.empty(codes.max() + 1, dtype=int)
    main[codes[order][first]] = order[first]
    main_of = main[codes]
    main_snr = snr[main_of]
    # The finder's: no expected S/N where the main line carries none, so the
    # window stays fixed (``heuristic_filter.score_ion_envelope``).
    with np.errstate(divide="ignore", invalid="ignore"):
        expected_snr = np.where(
            np.isfinite(main_snr) & (main_snr > 0),
            main_snr * abundance / abundance[main_of],
            np.nan,
        )
    by_presence = (
        pd.to_numeric(match_isotope_df["ratio_scan_count"], errors="coerce")
        .notna()
        .to_numpy()
        if "ratio_scan_count" in match_isotope_df
        else None
    )
    return np.asarray(
        within_intensity_window(error, expected_snr, envelope_tolerance, by_presence),
        dtype=bool,
    )


def score_ions_by_fit(
    match_isotope_df: pd.DataFrame,
    fallback_sigma_ppm: float | None = None,
    reagent_offset: ReagentOffset | None = None,
    min_anchor_ions: int | None = None,
    envelope_tolerance: EnvelopeTolerance | None = None,
    model: MeasurementModel | None = None,
) -> pd.DataFrame:
    """Set each isotopologue's ``match_score`` to its ion's fit score (Stage A).

    The peak-centric engine adopts the fit score (`score_pattern_v2`) *deliberately*
    as its scoring engine -- unconditionally, not gated on the legacy
    ``MASCOPE_MATCH_SCORE_VERSION`` switch, per the epic's "coexist, don't replace"
    principle. Where the targeted matcher emits a per-isotopologue
    ``abundance_term * mz_term``, this replaces it with the consolidated ion-level
    fit quality: the whole predicted isotope envelope scored against the spectrum
    (mass, intensity, SNR-detectability), computed exactly as the aggregate match
    path does (`ion_score_v2` per ``target_ion_id`` with the sample's fitted mass
    accuracy). That accuracy is fitted over the target library's lines only
    (:func:`sample_mass_accuracy`), so every ion in the frame, a reference
    mirror's included, is scored at a width the mirror's own chance lines did
    not widen. Every isotopologue of an ion carries that ion's fit, so the
    single-owner arbitration in `invert_matches_to_peak_assignments` awards a
    contested peak to the better-corroborated assignment, not the one with the
    best single-peak mass hit.

    Call AFTER the gate (`seeded_scoring.gate_lines`: `apply_match_params` with
    the line model's height test, :func:`line_heights_within`): it zeroes
    ``sample_peak_intensity`` for isotopologues outside the m/z tolerance, and
    this treats any isotopologue the gating rejected (``match_score == 0``) as
    absent, so the fit score honours the gate's mass window, height test and
    intensity floor.

    The returned frame carries that verdict: an isotopologue the gating rejected
    comes back with ``sample_peak_intensity`` zeroed, not just excluded from the
    arithmetic. `apply_match_params` only zeroes the intensity of pairings outside
    the *m/z* tolerance or missing the isotope ratio by 100 % or more - one the
    gate rejected on the line model's height test or the intensity floor keeps
    its intensity, the signal the targeted ion sum counts - so without
    this the ownership guard in
    `invert_matches_to_peak_assignments` would let a pairing this function counted
    as ABSENT claim its peak anyway, carrying the ion's (possibly "assigned") fit
    score and blocking Stage B from explaining that peak. One gating decision, one
    frame.

    Real per-peak ``signal_to_noise`` (carried from the filestore by
    `compute_match_isotopes`) makes this the full v2 fit; rows without it are
    scored in `ion_score_v2`'s no-SNR mode. No-op (returns the frame
    unchanged) when empty or missing the required columns.

    NOTE: what this computes is the fit, which is NOT what the tier is read off.
    The confidence-tier bands sit on the EVIDENCE scale (fit x plausibility) --
    assigned/candidate = 0.75/0.45 on `PeakAssignmentConfig` (config.py). The fit
    is half of that product and stays the pure measurement; see
    `tier_for_evidence`. Per-instrument recalibration of the bands is a follow-up
    once verification labels accumulate.

    :param match_isotope_df: The gated match frame.
    :param fallback_sigma_ppm: The instrument class's width
        (``profiles.resolve_fallback_sigma_ppm``). A sample whose target library
        matched too few lines to fit a width is scored at it, the stand-in the
        untargeted stage takes (:func:`pattern_scoring_for`), so the two stages
        still score at one width. Without it such a sample is scored at
        ``score_pattern_v2``'s generic 2 ppm. Measured on the gate's bromide
        Orbitrap set, whose library matches two lines a sample, that generic
        width put 155 more of a loaded seed's rows at assigned tier once the
        seed's lines were out of the fit, and G1 rose from 8.0 to 15.3%. None
        keeps the generic width, for a caller with no instrument class to name.
    :param reagent_offset: What the reagent pre-pass's lines said about the
        offset (:func:`mass_accuracy.reagent_line_offset`). A sample whose
        target library matched too few lines to fit an offset is scored at it
        where it is beyond the width (:attr:`ReagentOffset.beyond_width`),
        which is the offset the untargeted stage is scored at too
        (:attr:`SampleMassAccuracy.scoring_mu_ppm`).
        Measured on the gate's labelled-nitrate set, whose curated lines are
        too few once its workaround entries are gone, the lines put the axis
        at -1.26 ppm and the run's own commits at -1.10, where the sample was
        otherwise scored at zero. None leaves such a sample uncorrected.
    :param min_anchor_ions: The distinct ions a fit's anchors must come from
        (:func:`sample_mass_accuracy`); a frame with fewer is scored at the two
        stand-ins above. Stage A passes :data:`STAGE_A_FIT_MIN_IONS`. None
        counts lines alone.
    :param envelope_tolerance: How well the run measures an isotope line's
        share, fitted on its own committed envelopes
        (:mod:`~mascope_backend.api.new.peak_assignments.envelope_fit`); None
        scores at today's 5% and threshold of 3, as Stage A's first pass does
        before the fit exists.
    :param model: The measurement model the frame is scored at instead of
        one fitted off it (:func:`score_frame_at`): its centre at each line's
        m/z, its width and its line-share tolerance, which then replaces
        ``envelope_tolerance``. Every pass but Stage A's first hands one: the
        run's v1 to Stage A's second pass and the seeded re-score, a decoy's
        control's (:mod:`decoy`), whose own rows are wrong formulas on a moved
        axis, and the recorded one to every reader outside a run. None fits
        the frame: Stage A's first pass, which is where v1 is fitted
        (``measurement_model.MODEL_V1``).
    :return: The gated frame with every ion's fit as its rows' ``match_score``.
    """
    if match_isotope_df.empty or not _FIT_SCORE_COLS.issubset(match_isotope_df.columns):
        return match_isotope_df

    df = match_isotope_df.copy()
    # Honour the gate (`seeded_scoring.gate_lines`): an isotopologue it
    # rejected (score 0) is absent to the fit score (its intensity may still be
    # set, e.g. on its m/z but outside the line model's height test at the
    # run's tolerance, or below the intensity floor).
    if "match_score" in df.columns:
        gated_out = pd.to_numeric(df["match_score"], errors="coerce").fillna(0.0) == 0
        df.loc[gated_out, "sample_peak_intensity"] = 0.0

    # The one measurement the untargeted stage is scored at too, read off this
    # same gated frame, with the same stand-ins where it measured nothing: the
    # class width for the width, the reagent lines' offset where it is beyond
    # the width.
    # The offset is None where neither measured one; the scorer reads that as
    # an uncorrected sample rather than a centred one.
    if model is None:
        model = MeasurementModel.v1(
            sample_mass_accuracy(
                df, reagent=reagent_offset, min_anchor_ions=min_anchor_ions
            ),
            fallback_sigma_ppm,
            envelope_tolerance,
        )
    # Return the GATED frame (not a fresh copy of the input): the zeroed intensities
    # are the record of which pairings this scoring counted as absent, and the
    # ownership guard downstream reads exactly that.
    df["match_score"] = score_frame_at(df, model)
    return df


def score_frame_at(scored_df: pd.DataFrame, model: MeasurementModel) -> pd.Series:
    """Every ion's fit in a gated frame, at a measurement model.

    Every ion at once, the fit ``ion_score_v2`` gives each one alone: each
    line's mass error read from the model's centre at the line's predicted
    m/z, in the model's width at that m/z (``MeasurementModel.fit_sigmas_ppm``,
    which the fit widens back to ``MeasurementModel.widths_ppm``: floored by a
    trend's absolute floor below its coverage), and its share at the model's
    tolerance. The mass gate reads a row's distance from the same centre in
    the same width (``MeasurementModel.z_of``).

    :param scored_df: A gated frame, an isotopologue the gate turned away
        already at zero intensity (:func:`score_ions_by_fit`).
    :param model: The model.
    :return: Each row's ion's fit, on the frame's index.
    """
    if scored_df.empty:
        return pd.Series(dtype=float, index=scored_df.index)
    mz_column = "mz" if "mz" in scored_df.columns else "sample_peak_mz"
    # Only a trend makes the centre and the width depend on the line's m/z.
    mz = (
        pd.to_numeric(scored_df[mz_column], errors="coerce").to_numpy(float)
        if model.trend is not None and mz_column in scored_df.columns
        else None
    )
    return ion_scores_v2(
        scored_df,
        "target_ion_id",
        sigma_ppm=model.fit_sigma_ppm if mz is None else model.fit_sigmas_ppm(mz),
        mu=model.scoring_mu_ppm if mz is None else model.centres_ppm(mz),
        tolerance=model.envelope_tolerance,
    )
