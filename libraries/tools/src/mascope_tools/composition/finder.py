"""Based on https://github.com/cheminfo/chemcalc"""

import warnings
from typing import Sequence

import pandas as pd
import polars as pl

from mascope_tools.composition import utils
from mascope_tools.composition.composition_search import find_compositions
from mascope_tools.composition.exceptions import (
    CompositionFinderWarning,
)
from mascope_tools.composition.heuristic_filter import (
    apply_heuristic_rules,
    complete_same_ion_family,
    elect_same_ion_families,
    match_isotopic_pattern,
    same_ion_family,
)
from mascope_tools.composition.isotope_labels import (
    _ion_charge,
    get_ionization_mech_string_list,
    get_neutral_mass_and_ionization_mech,
    get_unsaturation,
    process_isotopes,
    replace_atom_with_isotope,
    sort_matches_by_formula,
    update_ion_with_isotope_label,
)
from mascope_tools.composition.list_readings import (
    _elect_on_known_peak,
    _held_against,
    _pattern_is_evidence,
    _ScoredReading,
    _weigh,
    _Weighing,
    rivals_of_readings,
)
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
from mascope_tools.composition.rivals import (
    SCORED_RIVALS,
    committed_rivals,
)
from mascope_tools.composition.search_grids import (
    grids_for_targets,
    neutral_mass_bounds,
    neutral_mass_windows,
)
from mascope_tools.composition.search_outcomes import (
    EVERY_CANDIDATE_REFUSED,
    NO_FORMULA_IN_WINDOW,
    NOT_SEARCHED,
    REFUSED_CANDIDATES,
    SEARCH_OUTCOME,
    refused_candidates,
)


def _is_notebook():
    try:
        from IPython import get_ipython

        shell = get_ipython().__class__.__name__
        return shell == "ZMQInteractiveShell"
    except Exception:
        return False


def assign_compositions(
    peaks: pd.DataFrame,
    config: CompositionSearchConfig,
    heuristics: HeuristicFilterConfig | None = None,
    targets: Sequence[float] | None = None,
    scoring: PatternScoring | None = None,
    known: dict[float, ListReading] | None = None,
    known_prior: float = 1.0,
    closed_shell_rivals: bool = False,
) -> tuple[pd.DataFrame, dict[float, list[str]]]:
    """Assign molecular compositions to a set of peaks.

    :param peaks: DataFrame with 'mz' and 'intensity' columns, and optionally
        'signal_to_noise' - the per-peak noise estimate the fit score judges an
        absent isotopologue against.
    :type peaks: pd.DataFrame
    :param config: Configuration parameters for the composition search.
    :type config: CompositionSearchConfig
    :param heuristics: Optional heuristic filter configuration.
    :type heuristics: HeuristicFilterConfig, optional
    :param targets: When given, only peaks whose m/z is in this list have
        compositions enumerated for them; every peak in ``peaks`` still
        serves as isotope-pattern context, and every peak still gets a row
        in the result. Values must be the frame's own m/z values. This is
        what lets a caller search a few peaks of a spectrum at the cost of
        those few, with the pattern scored against the whole spectrum.
    :type targets: Sequence[float], optional
    :param scoring: How the sample's envelopes are predicted, matched and
        scored - its fitted mass width and offset, its match window, its
        abundance floor. Defaults to the fixed Orbitrap-shaped constants the
        finder used before a caller could describe the sample.
    :type scoring: PatternScoring, optional
    :param known: Peaks a list already read, by their m/z (the frame's own
        values, which must be among the targets), with the reading. There the
        reading is one candidate beside the grid's, and a rival takes the peak
        only where its evidence beats the reading's times ``known_prior`` by
        more than a tie and it explains the reading's own lines as well
        (:func:`_weigh`); the rival's rows then carry the reading under
        :data:`KNOWN_DISPLACED`. Where the reading keeps the peak, one row
        marked :data:`KNOWN_KEPT` says what the grid held against it, and none
        of its lines is claimed: they are the list's.
    :param known_prior: How much a list reading's evidence counts for against
        the grid's.
    :param closed_shell_rivals: Whether only a closed-shell formula can be a
        list reading's rival.
    :return: A DataFrame with assigned compositions and related information.
        An M0 row whose ion could also be read as a different neutral/adduct
        pair carries those readings under ``same_ion_alternatives``: the
        composition, ion and mechanism of each, the same peak explained the
        same well by a different split. The column is absent when no peak had
        such a family, and null on the rows that did not. A ``---`` row says
        why under ``search_outcome`` and ``refused_candidates`` (``search_outcomes``).
    :rtype: tuple[pd.DataFrame, dict[float, list[str]]]
    """
    # Convert peaks to Polars DataFrame
    peaks_df = pl.from_pandas(peaks).sort("mz")
    peaks_to_match = peaks_df.filter(
        pl.col("intensity") >= config.peak_height_threshold
    )
    if peaks_to_match.is_empty():
        warnings.warn(
            "No peaks above the intensity threshold. Returning empty results.",
            CompositionFinderWarning,
        )
        peaks_df = peaks_df.with_columns(
            formula=pl.lit("---"),
            ion=pl.lit("---"),
            isotope_label=pl.lit("---"),
            other_candidates=pl.lit(""),
            **{SEARCH_OUTCOME: pl.lit(NOT_SEARCHED)},
        )
        return peaks_df.to_pandas(), {}

    peaks_to_match = peaks_to_match.sort("mz")

    # Every peak above the threshold gets a row; the targets, when given, are
    # what is enumerated, not what is reported.
    reported_mzs = peaks_to_match["mz"].to_numpy()
    if targets is not None:
        peaks_to_match = peaks_to_match.filter(pl.col("mz").is_in(list(targets)))
    mzs = peaks_to_match["mz"].to_numpy()
    results_per_peak, assigned_mzs, mass_log_messages = [], set(), {}
    # The targets the search enumerated and found no formula of the opened
    # elements for: the rest of the unmatched peaks it never searched.
    empty_mzs: set = set()

    # One grid serves many targets, because the compositions the element box
    # allows are the same set for all of them and only the window into it moves.
    # Not one grid for the whole spectrum, though: a wide box over a TOF's
    # thousand-dalton range holds millions of compositions, so the targets are
    # walked in ascending mass bands and each band's grid is dropped when the
    # next begins. See :func:`grids_for_targets`.
    mechanisms = [
        utils.parse_ionization(name)
        for name in get_ionization_mech_string_list(config.ionizations)
    ]
    notations = [mechanism.mascope_notation for mechanism in mechanisms]

    known = known or {}
    for mz, grid in grids_for_targets(mzs, config, mechanisms):
        reading = known.get(float(mz))
        if reading is not None:
            # A list's peak is its own even where another envelope reached it
            # first; only a rival that beats the reading can take it.
            results_per_peak.extend(
                _elect_on_known_peak(
                    float(mz),
                    reading,
                    config,
                    grid,
                    heuristics,
                    peaks_df,
                    scoring,
                    assigned_mzs,
                    prior=known_prior,
                    closed_shell_rivals=closed_shell_rivals,
                    notations=notations,
                )
            )
            continue
        if mz in assigned_mzs:
            continue

        comp_results = find_compositions(mz, config, grid=grid)
        if not comp_results:
            empty_mzs.add(mz)

        if comp_results:
            candidates, log_messages = apply_heuristic_rules(
                comp_results, heuristics_config=heuristics
            )
            mass_log_messages[mz] = log_messages
            if candidates:
                candidates, all_matched_isotopes = match_isotopic_pattern(
                    candidates, peaks_df, scoring
                )
            else:
                all_matched_isotopes = []
            if not candidates:
                results_per_peak.append(
                    _refused_row(
                        mz, comp_results, refused_candidates(comp_results, heuristics)
                    )
                )
                continue
            # The best reading whose envelope holds the lines a reading cannot
            # do without - the ion's own, and the one the prediction leads with
            # (`heuristic_filter.match_isotopic_pattern` reports whether they
            # are there). Ranking orders good readings and impossible ones
            # alike, so the test is a filter and not a tie-break: committing the
            # top candidate regardless is how a `[M+Br2]-` phantom takes a peak
            # with no envelope at all, and refusing the peak because the top
            # candidate failed throws away the reading below it that did not.
            has_envelope = any(
                len(matched.get("masses", [])) > 0 for matched in all_matched_isotopes
            )
            chosen = next(
                (
                    index
                    for index, candidate in enumerate(candidates)
                    if _pattern_is_evidence(candidate)
                ),
                None,
            )
            if has_envelope and chosen is None:
                results_per_peak.append(
                    _refused_row(
                        mz,
                        comp_results,
                        refused_candidates(comp_results, heuristics, candidates),
                    )
                )
                continue
            chosen = 0 if chosen is None else chosen
            main_candidate = candidates[chosen].copy()
            main_candidate["mz"] = mz
            main_candidate["formula"] = main_candidate.get("formula", "---")
            main_candidate["other_candidates"] = _other_candidate_formulas(
                comp_results, main_candidate["formula"]
            )
            # How many of this peak's hypotheses its own evidence could not
            # separate. Measured here because here is the only place the
            # competitors still exist: the row keeps at most a handful of them
            # as `alternatives`, and a reader counting those is counting the
            # cap. It costs nothing extra - the candidates are scored already,
            # and the count is the tie the arbitration was going to report.
            # Anchored on the formula this row COMMITS, not on whichever
            # candidate the arbitration ranks first: this loop ranks on the fit
            # and commits the best reading whose envelope holds its required
            # lines, which need not top a ranking by fit x plausibility.
            main_candidate |= committed_rivals(candidates, main_candidate)
            # Elected again over every reading of its ion, the readings the
            # window's row cap left out of the election among them: one family
            # enumerator gives the search's rows and the list's matches theirs
            # (`heuristic_filter.same_ion_family`). The density above is the
            # ion's, so it stays whichever reading of the ion the row names.
            main_candidate = complete_same_ion_family(
                main_candidate,
                same_ion_family(
                    str(main_candidate.get("ion") or ""), notations, config, heuristics
                ),
            )

            if has_envelope:
                # The chosen candidate's OWN envelope: the two lists are aligned
                # index for index, and taking the first non-empty one instead
                # stamped one composition's isotope pattern onto another's row.
                isotopic_results, assigned_mzs = process_isotopes(
                    main_candidate, [all_matched_isotopes[chosen]], assigned_mzs
                )
                results_per_peak.extend(isotopic_results)
            else:
                # No isotopic pattern matched, just add the main result
                main_candidate["isotope_label"] = "M0"
                results_per_peak.append(main_candidate)
                assigned_mzs.add(main_candidate["mz"])

    results_per_peak += _unmatched_rows(set(reported_mzs) - assigned_mzs, empty_mzs)

    matches = pd.DataFrame(results_per_peak)
    # --- Format results --- #
    # One row per peak, so two candidates that both explain it are cut down to
    # one here. Which one survives decides more than which formula is reported:
    # a candidate is a whole envelope, and dropping its monoisotopic row leaves
    # the isotopologues it named belonging to nothing. So a row that IS somebody's
    # monoisotopic line outranks another candidate's isotopologue for the same
    # peak, and only then does mass error decide.
    #
    # The loop above claims each row's m/z as it emits it and skips an m/z
    # already claimed, with one exception: a list's peak is elected on even
    # where an earlier envelope matched it as a line. There the election's
    # monoisotopic row, the kept reading's marker or the rival's, survives, and
    # the earlier envelope loses a line on a peak the list held before it.
    # Elsewhere this is a guard, since nothing in the loop's structure PROMISES
    # the collision cannot arise, and the cost of being wrong is an envelope's
    # isotopologues outliving it. mz_error_ppm is signed, so rank on its
    # magnitude: the row kept has to be the closest match, not the one furthest
    # BELOW its prediction.
    sort_by = [c for c in ["mz"] if c in matches.columns]
    if "isotope_label" in matches.columns:
        matches = matches.assign(_not_m0=matches["isotope_label"] != "M0")
        sort_by.append("_not_m0")
    if "mz_error_ppm" in matches.columns:
        matches = matches.assign(_mz_error_abs=matches["mz_error_ppm"].abs())
        sort_by.append("_mz_error_abs")
    matches = matches.sort_values(by=sort_by)
    # Drop duplicate m/z entries, keeping the closest match
    matches = matches.drop_duplicates(subset=["mz"], keep="first")
    matches = matches.drop(columns=["_not_m0", "_mz_error_abs"], errors="ignore")
    matches = sort_matches_by_formula(matches)
    # Add isotope label to ion string
    matches = update_ion_with_isotope_label(matches)
    # Show mz, formula, ion, isotope_label and then all other columns
    first_columns = [
        c
        for c in ["mz", "formula", "ion", "isotope_label", "ionization_mechanism"]
        if c in matches.columns
    ]
    cols = first_columns + [col for col in matches.columns if col not in first_columns]
    matches = matches[cols].reset_index(drop=True)

    return matches, mass_log_messages


def _unmatched_rows(unmatched: set, empty_mzs: set) -> list[dict]:
    """The ``---`` rows of the peaks nothing claimed: a target the search
    found no formula for, or a peak it never searched. A peak whose every
    candidate was refused has its row already, which the de-duplication below
    keeps, as the first of the peak's rows."""
    return [
        {
            "mz": mz,
            "formula": "---",
            "ion": "---",
            "isotope_label": "---",
            "other_candidates": "",
            SEARCH_OUTCOME: NO_FORMULA_IN_WINDOW if mz in empty_mzs else NOT_SEARCHED,
        }
        for mz in unmatched
    ]


def _refused_row(mz: float, comp_results: list[dict], refused: list[dict]) -> dict:
    """The ``---`` row of a peak whose every candidate a test refused: its
    runner-up formulas, the outcome, and the closest refused candidates
    (``search_outcomes.refused_candidates``)."""
    return {
        "formula": "---",
        "ion": "---",
        "mz": mz,
        "other_candidates": _other_candidate_formulas(comp_results),
        "isotope_label": "---",
        SEARCH_OUTCOME: EVERY_CANDIDATE_REFUSED,
        REFUSED_CANDIDATES: refused,
    }


__all__ = [
    "EXPLAINED_EXCESS",
    "HELD_BY_LIBRARY",
    "HELD_BY_LINES",
    "KNOWN_DISPLACED",
    "KNOWN_KEPT",
    "KNOWN_RIVALS",
    "ListReading",
    "ReadingRivals",
    "SCORED_RIVALS",
    "_ScoredReading",
    "_Weighing",
    "_held_against",
    "_ion_charge",
    "_other_candidate_formulas",
    "_weigh",
    "assign_compositions",
    "elect_same_ion_families",
    "find_compositions",
    "get_ionization_mech_string_list",
    "get_neutral_mass_and_ionization_mech",
    "get_unsaturation",
    "grids_for_targets",
    "match_isotopic_pattern",
    "neutral_mass_bounds",
    "neutral_mass_windows",
    "process_isotopes",
    "replace_atom_with_isotope",
    "rivals_of_readings",
    "sort_matches_by_formula",
    "update_ion_with_isotope_label",
]
