"""What a run fits of its sample and records of how it scored.

The sample's mass accuracy, fitted off Stage A's lines
(:func:`sample_mass_accuracy`), the pattern scoring the untargeted stage reads
the sample at (:func:`pattern_scoring_for`), and the snapshots a run keeps on
its row: the signal-to-noise it scored on, how it matched a line, and its
measurement model (:func:`signal_to_noise_snapshot`,
:func:`scoring_snapshot`, :func:`measurement_model_record`).

Split from ``engine``, which re-exports every name here, so
``from ...engine import scoring_snapshot`` keeps working. Of its six modules
this one imports ``row_sources`` alone.
"""

from collections.abc import Callable

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from mascope_backend.api.new.peak_assignments.row_sources import target_library_rows
from mascope_tools.composition.mass_accuracy import (
    MASS_ACCURACY_MIN_ANCHORS,
    ReagentOffset,
    SampleMassAccuracy,
    fit_sample_mass_accuracy,
    mass_accuracy_anchors,
)
from mascope_tools.composition.measurement_model import MeasurementModel
from mascope_tools.composition.models import PatternScoring
from mascope_tools.composition.scoring import pattern_scoring_for_model


#: The key a run's measurement model record keeps the sample's calibrated
#: window under (``calibrated_window.CALIBRATED_WINDOW``).
CALIBRATED_WINDOW_KEY = "calibrated_window"
#: The key the record holds the run's instrument class under
#: (``tof_facts.INSTRUMENT_CLASS``).
INSTRUMENT_CLASS_KEY = "instrument_class"


#: The distinct target ions Stage A's matched lines must come from before a
#: sample's own offset and width are fitted off them. One ion's lines share
#: that ion's own mass error, so counted as lines, a few bright ions with many
#: lines each - a large carbon count, S, Cl, Br - would calibrate the run on
#: themselves: their error the offset, their lines' agreement the width, and
#: every other row of both stages judged there. As many ions as the fit asks
#: for lines. Stage A is the only frame a model is fitted on before the
#: commits (``measurement_model.MODEL_V1``); the seeded chain fits none.
#:
#: Measured on the gate before it was set. Two sets fitted on fewer: the dense
#: uronium Orbitrap set on lines of five ions in each of its six samples, and
#: one labelled-nitrate sample on four. So few ions do not say where the axis
#: sits: on the uronium set their own medians spread from -0.26 to +0.81 ppm,
#: and the fits put the centre at 0.00 to -0.09 where each run's own
#: calibration, over 101 to 414 of its commits, put it at -0.18 to -0.23.
#: Falling back moved the centre by at most 0.09 ppm and the width from 0.17 to
#: 0.41 ppm to the class's 0.3; 114 of 9,100 committed rows changed, and the
#: runs' own calibrations did not move. A minimum of five would have moved the
#: nitrate sample alone, and four nothing.
STAGE_A_FIT_MIN_IONS = MASS_ACCURACY_MIN_ANCHORS


def sample_mass_accuracy(
    match_isotope_df,
    reagent: ReagentOffset | None = None,
    min_anchor_ions: int | None = None,
) -> SampleMassAccuracy:
    """Fit a sample's mass accuracy off the frame its Stage A fit was scored on.

    The fit runs over the target library's rows alone
    (:func:`target_library_rows`). Stage A scores its own ions at this width
    (:func:`score_ions_by_fit`) and the untargeted stage is scored at it, so
    both stages leave a reference mirror's lines out of it.

    :param match_isotope_df: The gated, fit-scored Stage A match frame.
    :param reagent: What the reagent pre-pass's lines said
        (:func:`mass_accuracy.reagent_line_offset`), carried beside the fit
        and never into it: the offset falls back to it only where the fit
        measured none.
    :param min_anchor_ions: The distinct ions the anchors must come from for
        either number to be measured; fewer, and the frame measured neither,
        however many lines they matched. One ion's lines share that ion's own
        mass error, so a bright ion matching eight of them alone would fit its
        own error as the offset and the floor as the width. Stage A asks for
        :data:`STAGE_A_FIT_MIN_IONS`. None counts lines alone.
    :return: The fitted offset and width, how many of the target library's
        matched lines they were fitted from and of how many ions, and the
        reagent lines' reading.
    """
    rows = target_library_rows(match_isotope_df)
    anchors = mass_accuracy_anchors(rows)
    anchor_ions = (
        int(rows.loc[anchors.index, "target_ion_id"].nunique())
        if "target_ion_id" in rows.columns
        else 0
    )
    if min_anchor_ions is not None and anchor_ions < min_anchor_ions:
        return SampleMassAccuracy(
            anchors=len(anchors), reagent=reagent, anchor_ions=anchor_ions
        )
    mu, sigma = fit_sample_mass_accuracy(rows)
    return SampleMassAccuracy(
        mu_ppm=mu,
        sigma_ppm=sigma,
        anchors=len(anchors),
        reagent=reagent,
        anchor_ions=anchor_ions,
    )


def pattern_scoring_for(
    match_params,
    model: MeasurementModel,
    resolution: Callable[[float], float] | None = None,
) -> PatternScoring:
    """How the untargeted stage scores this sample's isotope envelopes: at
    the run's measurement model.

    Everything the composition finder needs to judge a candidate as a
    measurement of THIS sample rather than of a generic Orbitrap: the width its
    mass errors actually have, the centre they sit at (read at each line's m/z
    where it follows one), the line-share tolerance, the window a line may be
    matched in, and how deep an envelope may be predicted. The derivation is
    the library's (:func:`scoring.pattern_scoring_for_model`), so an outside
    engine reading the sample through the SDK computes the same object from
    the run's record; this names what the engine hands it.

    In a run the model is its v1 (``measurement_model.MODEL_V1``): the fitted
    spread of the target library's own matched isotopologues, which is the
    instrument's measured accuracy on this sample, and its centre, with the
    instrument class's width and the reagent lines' centre standing in where
    the library matched too few ions. A reference mirror's lines are not part
    of that fit (:func:`target_library_rows`), because on a TOF they measure
    the match window. Judging a bromide set whose curated library holds two
    targets at the 5 ppm match tolerance instead would measure nothing: on a
    spectrum accurate to 0.3 ppm every candidate the search enumerated is then
    equally good and the election falls to the envelope alone. A decoy ranks
    at its control's model, a batch search at the sample's recorded one.

    :param match_params: The sample's resolved match parameters.
    :param model: The measurement model the run scores at.
    :param resolution: The file's resolving power as a function of m/z, or None
        where the run could not read one. With it, the predicted lines one peak
        of the file cannot separate are scored as one line, the sum of their
        shares: on a TOF the 13C peak also holds the 15N, 2H and 17O lines.
    :return: The scoring parameters for this sample's search.
    """
    return pattern_scoring_for_model(model, match_params, resolution)


#: The fewest peaks with a signal-to-noise over which the run records how the
#: column ranks against intensity; fewer, and the correlation is not read.
SNR_RANK_MIN_PEAKS = 30


def signal_to_noise_snapshot(peaks: pd.DataFrame) -> dict:
    """What a run records about the signal-to-noise it scored on.

    The fit reads each peak's ``signal_to_noise`` to decide whether a
    predicted line's absence is evidence, and a TOF file's column did not
    track height until its peaks were detected again under the fixed picker
    (a reference engine measured rank correlations of -0.07 to 0.17 on a TOF
    batch, where an Orbitrap file gives 0.99). The stored peak list does not
    say which picker wrote it, so the run records the column's own rank
    correlation with the intensity it scored on: near one is a noise estimate
    that follows the signal, near zero is one that does not. The intensity is
    what the engine scores (a TOF file's peak areas, an Orbitrap file's
    heights), so on a TOF the rank is against area, which is height times an
    m/z-dependent width.

    :param peaks: The peak frame the search scored over: ``intensity`` and,
        where the file carries one, ``signal_to_noise``.
    :return: A JSON-serializable dict for the run's scoring snapshot.
    """
    none = {"snr_source": "none", "snr_peaks": 0, "snr_intensity_spearman": None}
    if "signal_to_noise" not in peaks.columns:
        # "none": the file records no noise estimate, and every absent line
        # was judged by its expected share alone.
        return none
    snr = peaks["signal_to_noise"].to_numpy(dtype=float)
    intensity = peaks["intensity"].to_numpy(dtype=float)
    usable = np.isfinite(snr) & (snr > 0) & np.isfinite(intensity) & (intensity > 0)
    if not usable.any():
        # A column with no value in it is no estimate either
        return none
    spearman = None
    # A constant column has no rank to read (and spearmanr warns on it)
    if (
        usable.sum() >= SNR_RANK_MIN_PEAKS
        and np.ptp(snr[usable]) > 0
        and np.ptp(intensity[usable]) > 0
    ):
        rho = spearmanr(snr[usable], intensity[usable])[0]
        spearman = round(float(rho), 4) if np.isfinite(rho) else None
    return {
        # "peak_list": the per-peak column the file's peak detection wrote
        "snr_source": "peak_list",
        "snr_peaks": int(usable.sum()),
        "snr_intensity_spearman": spearman,
    }


def scoring_snapshot(
    scoring: PatternScoring, peaks: pd.DataFrame | None = None
) -> dict:
    """What a run records about how it matched a line, beside its model.

    :param scoring: The scoring parameters the search actually used.
    :param peaks: The peak frame the search scored over, whose
        signal-to-noise is recorded (:func:`signal_to_noise_snapshot`);
        None records nothing about it.
    :return: A JSON-serializable dict for the run's model record.
    """
    snapshot = {
        "mz_tolerance_ppm": float(scoring.mz_tolerance_ppm),
        "abundance_floor": float(scoring.abundance_floor),
        # Whether the envelope was predicted at the file's resolving power, one
        # line per peak it can separate, or one line per isotopologue because
        # the run could read no resolution for the file.
        "lines_merged_at_resolution": scoring.resolution is not None,
    }
    if peaks is not None:
        snapshot.update(signal_to_noise_snapshot(peaks))
    return snapshot


def measurement_model_record(
    model: MeasurementModel,
    *,
    ranked_at: MeasurementModel | None = None,
    scoring: dict | None = None,
    gate: dict | None = None,
    window: dict | None = None,
    instrument_class: dict | None = None,
) -> dict:
    """The run's one record of its measurement model (:data:`MEASUREMENT_MODEL_KEY`).

    The model the rows were scored and capped at
    (``MeasurementModel.record``), which a reader outside the run rebuilds
    (``MeasurementModel.from_run_config``); where that is v2, the v1 the
    search ranked at beside it; how a line was matched
    (:func:`scoring_snapshot`); and what the mass gate measured and capped at
    it, with what its refit on the commits measured (``mass_gate``).

    The first gate round of step 2.1 turned on exactly this and the run could
    not answer it: whether the width was the sample's own or the instrument
    class's is the difference between a candidate a whole ppm off being refused
    and being elected, and the row it decided says nothing about it.

    :param model: The model the rows were scored and capped at.
    :param ranked_at: The model the search ranked at, where it is not ``model``.
    :param scoring: How the run matched a line; None where it recorded none.
    :param gate: The mass gate's summary; None for a pass with no gate.
    :param window: The sample's calibrated window, a fact the level reads
        beside the model and never the model itself
        (``calibrated_window.sample_window``); None for a pass that recorded
        none.
    :param instrument_class: R(200) of the file's width model and the class
        it gives, a fact the level reads (``tof_facts.run_instrument_class``);
        None for a pass that recorded none.
    :return: A JSON-serializable record.
    """
    record = model.record()
    if ranked_at is not None and ranked_at.version != model.version:
        record["ranked_at"] = ranked_at.record()
    if scoring is not None:
        record["scoring"] = scoring
    if gate is not None:
        record["gate"] = gate
    if window is not None:
        record[CALIBRATED_WINDOW_KEY] = window
    if instrument_class is not None:
        record[INSTRUMENT_CLASS_KEY] = instrument_class
    return record
