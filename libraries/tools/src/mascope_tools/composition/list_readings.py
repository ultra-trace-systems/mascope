"""What the formula search holds against the readings a list proposed.

Split out of :mod:`finder`: :func:`rivals_of_readings` scores a list's
readings beside the grid's candidates for their peaks, and the search's
election on a peak a list reading holds (:func:`_elect_on_known_peak`)
weighs the rivals that clear the list's prior.
"""

from dataclasses import dataclass, replace
from typing import Sequence

import numpy as np
import pandas as pd
import polars as pl

from mascope_tools.composition import utils
from mascope_tools.composition.arbitration import tie_gap, unseparated
from mascope_tools.composition.composition_search import find_compositions
from mascope_tools.composition.grid import NeutralGrid, admits
from mascope_tools.composition.heuristic_filter import (
    FALLBACK_SIGMA_PPM,
    ISOTOPE_CANDIDATE_LIMIT,
    PATTERN_BASE_SNR,
    PATTERN_REQUIRED_LINES,
    apply_heuristic_rules,
    complete_same_ion_family,
    elect_same_ion_families,
    formula_plausibility,
    match_isotopic_pattern,
    neutral_is_closed_shell,
    same_ion_family,
)
from mascope_tools.composition.isotope_labels import (
    get_ionization_mech_string_list,
    process_isotopes,
)
from mascope_tools.composition.line_model import line_detectable, tracks
from mascope_tools.composition.models import (
    CompositionSearchConfig,
    HeuristicFilterConfig,
    PatternScoring,
)
from mascope_tools.composition.reading_terms import (
    EXPLAINED_EXCESS,
    HELD_BY_LIBRARY,
    HELD_BY_LINES,
    KNOWN_DISPLACED,
    KNOWN_KEPT,
    KNOWN_RIVALS,
    ListReading,
    ReadingRivals,
    _other_candidate_formulas,
)
from mascope_tools.composition.rivals import committed_rivals, scored_rivals
from mascope_tools.composition.search_grids import grids_for_targets


def rivals_of_readings(
    peaks: pd.DataFrame,
    config: CompositionSearchConfig,
    readings: Sequence[ListReading],
    heuristics: HeuristicFilterConfig | None = None,
    scoring: PatternScoring | None = None,
    closed_shell_only: bool = False,
) -> list[ReadingRivals | None]:
    """The grid's rivals for readings a list, not the search, proposed.

    A list hit wins its peak before the search runs, so the compositions the
    element box holds for that mass are never enumerated there, and the hit's
    density counts only the other list formulas that matched it. This asks the
    grid the question the search asks of every peak it elects on: which of the
    box's formulas fit the peak, and how many of them the evidence cannot
    separate from the one the list named. The reading is scored beside them by
    the same fit, so one scale ranks them all. Nothing is committed or claimed:
    the peaks keep the readings they had.

    The reading's own ion is one hypothesis however the box splits it, so a
    grid candidate making the same ion is not a rival: a same-ion split is the
    nitrogen-ambiguity rule's question, not this one's.

    :param peaks: The sample's peaks, with ``mz`` and ``intensity`` and, where
        the file has one, ``signal_to_noise`` - the whole spectrum, since an
        envelope is scored against every line.
    :param config: The search the grid is built from, as the untargeted stage
        runs it.
    :param readings: The list readings to measure.
    :param heuristics: The heuristic filter the search applies.
    :param scoring: The sample's scoring parameters.
    :param closed_shell_only: Whether only a closed-shell neutral can be a
        rival. A radical is never held at assigned, so a caller asking whether a
        plausible alternative competes leaves radicals out; they then take no
        part in the count, the gap it is judged at included.
    :return: One result per reading, in order; None where the reading's formula
        or channel cannot be read.
    """
    results: list[ReadingRivals | None] = [None] * len(readings)
    if not readings:
        return results
    peaks_df = pl.from_pandas(peaks).sort("mz")
    mechanisms = [
        utils.parse_ionization(name)
        for name in get_ionization_mech_string_list(config.ionizations)
    ]
    order = sorted(range(len(readings)), key=lambda index: readings[index].mz)
    target_mzs = np.array([readings[index].mz for index in order], dtype=float)
    for index, (mz, grid) in zip(
        order, grids_for_targets(target_mzs, config, mechanisms)
    ):
        scored = _score_reading(
            mz,
            readings[index],
            config,
            grid,
            heuristics,
            peaks_df,
            scoring,
            closed_shell_only=closed_shell_only,
        )
        results[index] = None if scored is None else scored.rivals
    return results


@dataclass(frozen=True)
class _ScoredReading:
    """A list reading and the grid's candidates for its peak, scored together.

    :param own: The reading, shaped as a candidate (:func:`_reading_candidate`).
    :param scored: Every candidate scored, the reading among them, in the
        scorer's ranked order.
    :param isotopes: Each scored candidate's matched envelope, index for index.
    :param found: What the grid held for the mass, before any filter.
    :param rivals: The count and the named rivals (:class:`ReadingRivals`).
    """

    own: dict
    scored: list
    isotopes: list
    found: list
    rivals: ReadingRivals


def _score_reading(
    mz: float,
    reading: ListReading,
    config: CompositionSearchConfig,
    grid: NeutralGrid | None,
    heuristics: HeuristicFilterConfig | None,
    peaks_df: pl.DataFrame,
    scoring: PatternScoring | None,
    *,
    closed_shell_only: bool,
) -> _ScoredReading | None:
    """Score a list reading beside the grid's candidates for its peak.

    :return: The scored set and the rivals it holds; None where the reading
        cannot be read.
    """
    own = _reading_candidate(reading)
    if own is None:
        return None
    found = find_compositions(mz, config, grid=grid)
    kept, _ = (
        apply_heuristic_rules(found, heuristics_config=heuristics)
        if found
        else ([], [])
    )
    grid_candidates = [
        candidate
        for candidate in kept
        if utils.ion_identity(candidate.get("ion")) != utils.ion_identity(own["ion"])
        and (
            not closed_shell_only
            or neutral_is_closed_shell(str(candidate.get("formula") or ""))
        )
    ]
    # The nearest ions, each elected from its splits as the untargeted search's
    # are, with the reading among them whatever its mass error.
    hypotheses = elect_same_ion_families(grid_candidates)
    hypotheses.sort(key=lambda c: abs(float(c.get("composition_error_ppm") or 0.0)))
    scored, isotopes = match_isotopic_pattern(
        [own["candidate"], *hypotheses[: ISOTOPE_CANDIDATE_LIMIT - 1]],
        peaks_df,
        scoring,
    )
    fits = [(c.get("formula"), c.get("isotopic_pattern_score")) for c in scored]
    counted = unseparated(fits, around=own["formula"])
    tied = unseparated(fits, around=own["formula"], by_fit=True)
    best_by_formula: dict[str, dict] = {}
    own_fit = 0.0
    for candidate in scored:
        if utils.ion_identity(candidate.get("ion")) == utils.ion_identity(own["ion"]):
            own_fit = float(candidate.get("isotopic_pattern_score") or 0.0)
            continue
        best_by_formula.setdefault(str(candidate.get("formula")), candidate)
    rivals = ReadingRivals(
        density=len(counted),
        rivals=_named_rivals(counted, best_by_formula, own["formula"]),
        fit_score=own_fit,
        candidates=len(grid_candidates),
        in_grid=admits(config, own["counts"]),
        fit_tied=_named_rivals(
            [f for f in tied if f not in counted], best_by_formula, own["formula"]
        ),
        # One ion is one hypothesis, however many splits of it the window held.
        unscored=len(_ions(grid_candidates) - _ions(scored)),
        scored=scored_rivals(scored, own["formula"], own["ion"]),
    )
    return _ScoredReading(
        own=own, scored=scored, isotopes=isotopes, found=found, rivals=rivals
    )


def _named_rivals(formulas, best: dict, own: str) -> tuple[dict, ...]:
    """Rivals as :class:`ReadingRivals` names them, each by its best reading."""
    return tuple(
        {
            "formula": formula,
            **{key: best[formula].get(key) for key in ("ion", "ionization_mechanism")},
            "fit_score": float(best[formula].get("isotopic_pattern_score") or 0.0),
            "mz_error_ppm": best[formula].get("composition_error_ppm"),
        }
        for formula in formulas
        if formula != own and formula in best
    )


def _ions(candidates: list) -> set:
    return {utils.ion_identity(candidate.get("ion")) for candidate in candidates}


@dataclass(frozen=True)
class _Weighing:
    """How a list reading fared against the grid's candidates for its peak.

    :param winner: The index of the rival that takes the peak; None where the
        reading keeps it.
    :param ahead: The index of the rival with the most evidence past the
        reading's times the prior, whether or not it could take the peak.
    :param unexplained: The reading's own tracking lines that rival's envelope
        does not explain, by m/z.
    """

    winner: int | None
    ahead: int | None = None
    unexplained: tuple[float, ...] = ()


def _weigh(
    scored: _ScoredReading, prior: float, scoring: PatternScoring | None
) -> _Weighing:
    """Weigh a list reading against the grid's candidates for its peak.

    A rival takes the peak where its evidence (fit times plausibility) exceeds
    the reading's times the prior by more than the gap the density counts ties
    at, its envelope holds the lines a reading cannot do without, and it
    explains the reading's own lines as well (:func:`_tracking_lines`,
    :func:`_explained_masses`). The fit charges a reading for a line it predicts
    and the spectrum lacks, and never charges a rival for a line the spectrum
    holds and it leaves unexplained, so the lines are asked separately. The
    prior orders a near-tie; it never lets a rival in on a tie.

    :return: The winner, the index of the rival with the most evidence past
        the prior, and the reading's lines that rival leaves unexplained.
    """
    evidences = [
        float(candidate.get("isotopic_pattern_score") or 0.0)
        * formula_plausibility(str(candidate.get("formula") or ""))
        for candidate in scored.scored
    ]
    if not evidences:
        return _Weighing(winner=None)
    own_index = next(
        (
            index
            for index, candidate in enumerate(scored.scored)
            if utils.ion_identity(candidate.get("ion"))
            == utils.ion_identity(scored.own["ion"])
        ),
        None,
    )
    own_evidence = 0.0 if own_index is None else evidences[own_index]
    gap = tie_gap(max(evidences))
    ahead = sorted(
        (
            index
            for index, candidate in enumerate(scored.scored)
            if index != own_index
            and _pattern_is_evidence(candidate)
            and evidences[index] > own_evidence * prior + gap
        ),
        key=lambda index: (-evidences[index], index),
    )
    if not ahead:
        return _Weighing(winner=None)
    lines = _tracking_lines(scored, own_index, scoring)
    unexplained = {
        index: tuple(sorted(lines - _explained_masses(scored.isotopes[index])))
        for index in ahead
    }
    winner = next((index for index in ahead if not unexplained[index]), None)
    return _Weighing(winner=winner, ahead=ahead[0], unexplained=unexplained[ahead[0]])


def _tracking_lines(
    scored: _ScoredReading, own_index: int | None, scoring: PatternScoring | None
) -> frozenset[float]:
    """The lines of a reading's envelope that are evidence for it.

    A line is one the spectrum was expected to show - the fit's own
    detectability gate, at the run's fitted threshold where its response curve
    set one (``line_model.line_detectable``) - and whose mass error follows the
    ion's own line within ``line_model.TRACKING_WIDTHS`` of the sample's width,
    the mass gate's notion of an isotopologue that corroborates its row
    (``line_model.tracks``). A line any rival of the same
    nominal envelope predicts at the same place, such as a CHO reading's 13C
    line, is explained by that rival too, so the lines only tell readings apart
    where the envelope is distinctive.

    :return: The lines' observed m/z.
    """
    if own_index is None:
        return frozenset()
    envelope = scored.isotopes[own_index]
    masses = np.asarray(envelope.get("masses", []), dtype=float)
    predicted = np.asarray(envelope.get("predicted_intensities", []), dtype=float)
    errors = np.asarray(envelope.get("mass_errors_ppm", []), dtype=float)
    if masses.size < 2 or not predicted[0] > 0:
        return frozenset()
    base_snr = scored.scored[own_index].get(PATTERN_BASE_SNR)
    scoring = scoring or PatternScoring()
    width = scoring.sigma_ppm or FALLBACK_SIGMA_PPM
    lines = set()
    for index in range(1, masses.size):
        if not masses[index]:
            continue
        if line_detectable(
            predicted[index] / predicted[0],
            base_snr,
            tolerance=scoring.envelope_tolerance,
        ) and tracks(errors[index], errors[0], width):
            lines.add(float(masses[index]))
    return frozenset(lines)


def _explained_masses(envelope: dict) -> frozenset[float]:
    """The lines an envelope explains, by their observed m/z.

    A line it matched and predicts at least half of: a coincidence of mass, such
    as a trace 33S line on a peak a 29Si line fills, explains nothing.
    """
    return frozenset(
        float(mass)
        for mass, excess in zip(
            envelope.get("masses", []), envelope.get("intensity_errors", [])
        )
        if mass and excess <= EXPLAINED_EXCESS
    )


def _reading_candidate(reading: ListReading) -> dict | None:
    """A list reading, shaped as the search shapes a candidate it enumerated.

    :return: The candidate, its Hill formula, ion and element counts; None where
        the formula or the channel cannot be read.
    """
    try:
        composition = utils.parse_composition(reading.formula)
        counts = {symbol: count for symbol, count in composition.items() if count}
        mechanism = utils.parse_ionization(reading.ionization_mechanism)
        ion = utils.combine_counts_and_ionization(counts, mechanism)
        neutral_mass = utils.composition_mass(composition)
        formula = utils.to_hill_order(counts)
    except Exception:  # noqa: BLE001 - a reading nobody can parse has no rivals
        return None
    return {
        "formula": formula,
        "ion": ion,
        "counts": counts,
        "candidate": {
            "formula": formula,
            "ion": ion,
            "ionization_mechanism": mechanism.mascope_notation,
            "composition_error_ppm": float(reading.mz_error_ppm or 0.0),
            "neutral_mass": neutral_mass,
            "unsaturation": None,
            "observed_mass": float(reading.mz),
        },
    }


def _pattern_is_evidence(candidate: dict) -> bool:
    """Whether a scored candidate's isotope pattern supports committing it.

    The two lines a reading cannot do without are the ion's own and the one the
    prediction leads with, and `match_isotopic_pattern` reports whether they are
    there. Read off that flag rather than off a zero score: the v2 fit CHARGES
    an absent line rather than refusing on it, so a reading whose brightest
    predicted line is missing now scores low instead of scoring nothing, and a
    zero no longer names the failure by itself.
    """
    return bool(candidate.get(PATTERN_REQUIRED_LINES, False))


def _elect_on_known_peak(
    mz: float,
    reading: ListReading,
    config: CompositionSearchConfig,
    grid: NeutralGrid | None,
    heuristics: HeuristicFilterConfig | None,
    peaks_df: pl.DataFrame,
    scoring: PatternScoring | None,
    assigned_mzs: set,
    *,
    prior: float,
    closed_shell_rivals: bool,
    notations: Sequence[str],
) -> list[dict]:
    """The rows a list reading's peak gets: a kept marker, or a rival's envelope.

    A rival that takes the peak is a committed winner as the main loop's is,
    and is elected again over its ion's whole family the same way
    (:func:`heuristic_filter.complete_same_ion_family`), so one ion gets one
    reading whether or not a list names its peak.

    :param assigned_mzs: The m/z the search has claimed so far, updated in
        place.
    :param notations: Every mechanism the search runs, which the rival's
        family is enumerated through.
    :return: The rows to report for the peak and any lines a rival claimed.
    """
    measured = _score_reading(
        mz,
        reading,
        config,
        grid,
        heuristics,
        peaks_df,
        scoring,
        closed_shell_only=closed_shell_rivals,
    )
    weighing = (
        _Weighing(winner=None) if measured is None else _weigh(measured, prior, scoring)
    )
    winner = None if reading.keeps_peak else weighing.winner
    if winner is None:
        assigned_mzs.add(mz)
        return [
            {
                "mz": mz,
                "formula": reading.formula
                if measured is None
                else measured.own["formula"],
                "ion": "---" if measured is None else measured.own["ion"],
                "isotope_label": "M0",
                "other_candidates": "",
                KNOWN_KEPT: True,
                KNOWN_RIVALS: None
                if measured is None
                else _held_against(measured, weighing, prior),
            }
        ]
    candidates = measured.scored
    main_candidate = candidates[winner].copy()
    main_candidate["mz"] = mz
    main_candidate["other_candidates"] = _other_candidate_formulas(
        measured.found, main_candidate["formula"]
    )
    main_candidate.update(committed_rivals(candidates, main_candidate))
    # Before the displaced reading's record weighs the rival's formula: it is
    # the reading the row names that the record weighs.
    main_candidate = complete_same_ion_family(
        main_candidate,
        same_ion_family(
            str(main_candidate.get("ion") or ""), notations, config, heuristics
        ),
    )
    own_fit = measured.rivals.fit_score
    main_candidate[KNOWN_DISPLACED] = {
        # The list's peak: the rival's own line is matched where the rival
        # predicts it, which is this peak on every reading that got here.
        "peak_mz": mz,
        "formula": measured.own["formula"],
        "ion": measured.own["ion"],
        "ionization_mechanism": measured.own["candidate"]["ionization_mechanism"],
        "fit_score": own_fit,
        "evidence": own_fit * formula_plausibility(measured.own["formula"]),
        "rival_evidence": float(main_candidate.get("isotopic_pattern_score") or 0.0)
        * formula_plausibility(str(main_candidate["formula"])),
        "prior": prior,
    }
    main_candidate[KNOWN_RIVALS] = measured.rivals
    rows, _ = process_isotopes(
        main_candidate, [measured.isotopes[winner]], assigned_mzs
    )
    return rows


def _held_against(
    measured: _ScoredReading,
    weighing: _Weighing,
    prior: float,
) -> ReadingRivals:
    """What the grid held against a reading that kept its peak.

    Names the rival that cleared the prior and why it still did not take the
    peak; the measurement as it was where no rival cleared the prior.
    """
    if weighing.winner is not None:
        # Only a reading that keeps its peak whatever the grid holds gets here
        # with a winner: the rival that would have taken it.
        held, why, unexplained = weighing.winner, HELD_BY_LIBRARY, ()
    elif weighing.ahead is not None:
        held, why, unexplained = weighing.ahead, HELD_BY_LINES, weighing.unexplained
    else:
        return measured.rivals
    rival = measured.scored[held]
    return replace(
        measured.rivals,
        held_against={
            "formula": rival.get("formula"),
            "ion": rival.get("ion"),
            "ionization_mechanism": rival.get("ionization_mechanism"),
            "fit_score": float(rival.get("isotopic_pattern_score") or 0.0),
            "prior": prior,
            "why": why,
            "unexplained_lines": list(unexplained),
        },
    )
