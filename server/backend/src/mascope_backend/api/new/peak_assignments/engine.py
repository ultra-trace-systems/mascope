"""
Pure transformation logic for peak-centric assignment.

Inverts target-anchored match results (one row per target isotope) into
peak-anchored assignments (one row per observed peak), applies the
single-owner-per-peak arbitration, and maps untargeted composition-finder
results onto the same row shape.

No database access happens here - everything is DataFrame/dict manipulation
so the arbitration logic stays unit-testable. The service layer owns
persistence.

The module is split. Every name other modules read from it is still read
from here: each public name it defined, the underscore helpers other modules
import, and the three imported names tests read. A name it only imported for
the code that moved is no longer on it, so a patch must target the module
that reads the name: patching ``engine`` does not reach the five modules
below it. Lowest first: ``row_sources`` (where a row came from, and the value
readers), ``run_snapshot`` (the sample's mass accuracy and what a run records
of how it scored), and beside each other ``second_channel`` (a reading's tier
and the second channel's rule and cap), ``fit_scoring`` (Stage A's fit
scores) and ``list_election`` (a row's rivals and readings, and the election
on the peaks the lists read). None of the five imports this module.
"""

import itertools
from collections.abc import Callable, Iterable, Iterator

import numpy as np
import pandas as pd

from mascope_backend.api.new.peak_assignments.fit_scoring import (
    ISOTOPE_FORMULA_LENGTH,
    _isotope_offset_label,
    drop_ions_claimed_elsewhere,
    fit_isotope_formula,
    line_heights_within,
    score_frame_at,
    score_ions_by_fit,
)
from mascope_backend.api.new.peak_assignments.list_election import (
    DISPLACED_BY_CLAIM,
    DISPLACED_BY_RIVAL,
    GRID_RIVALS,
    GRID_RIVALS_KEPT,
    LIST_PRIOR_WEIGHT,
    LIST_READING,
    MEASURED_SHORTLIST,
    RIVALS_PAST_CAP,
    ListedIon,
    ListElection,
    cap_alternatives,
    list_readings,
    listed_formula_identities,
    listed_ions,
    reading_as_alternative,
    record_displaced_list_readings,
    record_grid_rivals,
    record_same_ion_readings,
    record_stage_a_same_ion_readings,
    settle_list_election,
)
from mascope_backend.api.new.peak_assignments.monoisotopic import monoisotopic_positions
from mascope_backend.api.new.peak_assignments.row_sources import (
    _float_or_none,
    _score_or_none,
    _str_or_none,
    is_reference_mirror_row,
    is_target_library_row,
    named_by_a_list,
    reference_mirror_mask,
    target_library_rows,
    untargeted_targets,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    REFERENCE_IDENTITIES_COL,
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_UNASSIGNED,
    SOURCE_DATABASE,
)
from mascope_backend.api.new.peak_assignments.run_snapshot import (
    SNR_RANK_MIN_PEAKS,
    STAGE_A_FIT_MIN_IONS,
    measurement_model_record,
    pattern_scoring_for,
    sample_mass_accuracy,
    scoring_snapshot,
    signal_to_noise_snapshot,
)
from mascope_backend.api.new.peak_assignments.second_channel import (
    CORROBORATED_BY_ISOTOPOLOGUE,
    CORROBORATED_BY_LIST,
    CORROBORATED_BY_SECOND_CHANNEL,
    CORROBORATION_RULE,
    LIST_READING_RULE,
    PARTNER_ANY_CHANNEL,
    PARTNER_MODE_CHANNELS,
    PARTNER_RULE,
    SEARCH_READING_RULE,
    SHOWN_TIERS,
    SecondChannelRule,
    cap_second_channel,
    shows_molecule,
    tier_for_evidence,
    tier_under_ceiling,
)
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_ASSIGNED,
    TIER_BELOW_ASSIGNABILITY,
    TIER_CANDIDATE,
    TIER_UNASSIGNED,
)
from mascope_backend.api.new.peak_assignments.unexplained import UNEXPLAINED
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime
from mascope_tools.composition.arbitration import (
    CANDIDATE_DENSITY,
    arbitrate_candidates,
    density_of,
)
from mascope_tools.composition.calibration import (
    Calibration,
    apply_calibration,
    apply_corroboration,
    calibration_for,
    corroboration_by_mechanism,
)
from mascope_tools.composition.formula_shape import listed_in
from mascope_tools.composition.heuristic_filter import (
    SCORE_VERSION,
    element_counts,
    formula_plausibility,
)
from mascope_tools.composition.mass_accuracy import ReagentOffset, SampleMassAccuracy
from mascope_tools.composition.utils import formula_identity, ion_identity


# Sentinel so a caller can pass calibration=None (explicitly uncalibrated) distinctly from
# "not provided" (fall back to the in-code registry via calibration_for).
_CALIBRATION_UNSET = object()


def evidence_for(fit_score: float | None, formula: str | None) -> float | None:
    """Evidence for a committed formula: ``fit x plausibility``.

    The one place the product is spelled out for callers that hold a stored row
    rather than a live scoring frame - manual curation, the batch propagation, the
    import check. Both engine stages compute it inline instead, because they
    already carry the plausibility they arbitrated with and re-deriving it from
    the formula string would be a second, divergeable source of the same number.

    Plausibility is recomputed from the formula rather than read off whatever the
    row carries: it is a function of the formula (Seven Golden Rules), and inside a
    run's block of its windows (``formula_shape.graded_in``), so nothing is gained
    by trusting a number a caller could have made up, and an imported row is checked
    without asking its author to declare one. It never decides whether a write
    happens: an unparsable formula fails open at plausibility 1.0, the fit alone.

    :param fit_score: The row's fit score, or None.
    :param formula: The committed neutral formula, or None.
    :return: The evidence, or None when there is no fit score to weigh.
    """
    fit = _score_or_none(fit_score)
    if fit is None:
        return None
    if not formula:
        return fit
    try:
        return round(fit * float(formula_plausibility(formula)), 4)
    except Exception:  # plausibility must never decide whether a write happens
        return fit


def plausibility_for(formula: str | None) -> float | None:
    """This server's chemical plausibility for a committed formula, for storing.

    The other half of the product :func:`evidence_for` returns, spelled out for
    the same callers and for the same reason: manual curation and the import
    path both write it into ``provenance.plausibility``, which the peak
    inspector renders as this server's reading of the chemistry.

    Answers ``None`` where there is nothing this server can honestly claim - no
    formula, or one it could not parse. That second case needs stating, because
    ``formula_plausibility`` does not raise on it: it fails open to 1.0, which
    is the right answer for *weighing* a fit (an unreadable formula must not
    demote a row) and the wrong one for *displaying*, where it would assert
    perfect chemistry for a string nothing could read. Evidence therefore still
    comes out as the bare fit while the plausibility beside it reads as a dash,
    which is the honest rendering of "could not read it".

    :param formula: The row's committed neutral formula, or None.
    :return: The plausibility, or None when there is none to state.
    """
    if not formula:
        return None
    try:
        if element_counts(formula) is None:
            return None
        return round(float(formula_plausibility(formula)), 4)
    except Exception:  # chemistry must never decide whether a row is stored
        return None


def _row_reference_identities(row) -> list | None:
    """Reference identities carried on a match row, else None.

    Only reference-sourced isotope rows carry a non-empty list here; target and
    untargeted rows have NaN. Used to null the synthetic target FKs and to attach
    the one-to-many identities to the assignment's provenance.
    """
    value = row.get(REFERENCE_IDENTITIES_COL)
    return value if isinstance(value, list) and value else None


def calibration_meta(
    calibration,
    ionization_setup: dict | None = None,
    reagent_profile: str | None = None,
) -> dict | None:
    """What a run records about the confidence calibration it applied.

    The instrument class, whether the curve is provisional, and what it was fit
    from - the three fields every database-sourced row used to repeat in its
    provenance, now recorded once per run (``PeakAssignmentRun.confidence_calibration``)
    and folded back into each row by the detail read. ``None`` when the run was
    uncalibrated, which is what a reader takes to mean "no curve".

    A curve that records the ionization setups it was fit under adds them
    (``fit_setups``), and, given the setup the run searched under, whether it
    was not among them (``setup_mismatch``): the curve is applied either way,
    and this is where the run says it was applied across setups. A curve that
    records the reagent profile it was fit under adds it (``fit_profile``), and,
    given the profile the run resolved to, whether that was another
    (``profile_mismatch``).

    :param calibration: The calibration the run applied, or None.
    :param ionization_setup: The setup the run searched under, or None.
    :param reagent_profile: The reagent profile the run resolved to, or None.
    :return: The record for the run row, or None.
    """
    if calibration is None:
        return None
    meta = {
        "instrument": calibration.instrument,
        "provisional": calibration.provisional,
        "source": calibration.source,
    }
    setups = list(getattr(calibration, "ionization_setups", ()))
    if setups:
        meta["fit_setups"] = setups
        if ionization_setup is not None:
            meta["setup_mismatch"] = ionization_setup not in setups
    fit_profile = getattr(calibration, "reagent_profile", None)
    if fit_profile is not None:
        meta["fit_profile"] = fit_profile
        if reagent_profile is not None:
            meta["profile_mismatch"] = reagent_profile != fit_profile
    return meta


def _alternative_dict(
    row,
    reference_identities_by_formula: dict,
    main_isotope_ids: set | frozenset = frozenset(),
    main_mz_by_ion: dict | None = None,
) -> dict:
    """Build one runner-up candidate dict for a peak's ``alternatives`` list.

    Null the target FKs when the runner-up is itself a reference row, and attach
    the formula's reference identities (if any) so a runner-up known compound is
    still named.

    The isotopologue label is recorded the same way the winner's is, and on an
    isotopologue its formula. A runner-up is as free as the winner to be one of
    its ion's isotopologues, and promoting it by hand commits what these name:
    without them, the compound's main peak or its monoisotopic ion.
    """
    is_reference_row = _row_reference_identities(row) is not None
    formula = _str_or_none(row.get("target_compound_formula"))
    ion_id = _str_or_none(row.get("target_ion_id"))
    isotope_label = (
        "M0"
        if row.get("target_isotope_id") in main_isotope_ids
        else _isotope_offset_label(row["mz"], (main_mz_by_ion or {}).get(ion_id))
    )
    alternative = {
        "assigned_formula": formula,
        "ion_formula": _str_or_none(row.get("target_ion_formula")),
        "isotope_label": isotope_label,
        "isotope_formula": None
        if isotope_label == "M0"
        else fit_isotope_formula(row.get("target_isotope_formula")),
        # The adduct the runner-up was scored under. A formula is only half an
        # assignment - without the mechanism a promoted runner-up would land on
        # the ledger as an adductless claim, and a verification's identity
        # (peak + formula + mechanism) would be incomplete. Older rows predate
        # this key; curation falls back to the target ion's mechanism there.
        "ionization_mechanism_id": _str_or_none(row.get("ionization_mechanism_id")),
        "target_compound_id": (
            None if is_reference_row else _str_or_none(row.get("target_compound_id"))
        ),
        "target_ion_id": (
            None if is_reference_row else _str_or_none(row.get("target_ion_id"))
        ),
        "fit_score": _score_or_none(row.get("match_score")),
        "mz_error_ppm": _float_or_none(row.get("match_mz_error")),
        "plausibility": _float_or_none(row.get("_plaus")),
        "source": SOURCE_DATABASE,
    }
    formula_identities = reference_identities_by_formula.get(formula_identity(formula))
    if formula_identities:
        alternative["reference_identities"] = formula_identities
    return alternative


def _restates_winner(contenders: "pd.DataFrame", winner) -> "pd.Series":
    """Mask of contender rows that restate the winner's own hypothesis.

    Same formula through the same ionization mechanism is one explanation of the
    peak, however many rows carried it into the frame and however each spelled
    it (:func:`formula_identity`) - the reference mirror sits in the same frame
    as the curated targets, so a compound that is both a target and a known
    reference contributes two rows, and two targets can share a formula
    outright. Excluding the winner by position alone left those twins in
    `alternatives`, where the inspector rendered them exactly like the committed
    assignment: the peak's own answer offered back as a close alternative.

    The isotope label adds nothing to that identity. Within one ion the matcher
    already forbids two isotopes from holding the same peak - `_match_assign`
    keeps a per-ion set of claimed peaks and awards a contested one to the higher
    relative abundance - so the winner's own ion is represented here exactly once.
    Two ions that share a formula and a mechanism can still claim one peak through
    different isotopologues, and that row is dropped as well: an alternative
    carries no isotope label, so it would render as the bare committed formula,
    which is the duplicate this screen exists to remove.

    :param contenders: The peak's rows other than the winning one, carrying
        ``_formula_key``.
    :param winner: The row that won the peak.
    :return: Boolean mask, True where the row is the winner's hypothesis again.
    """
    same = contenders["_formula_key"] == str(winner["_formula_key"])
    if "ionization_mechanism_id" in contenders.columns:
        same &= contenders["ionization_mechanism_id"].astype(str) == str(
            winner.get("ionization_mechanism_id")
        )
    return same


def _reference_copies(matched: "pd.DataFrame") -> "pd.Series":
    """Mask of reference mirror rows that restate a target library row on their peak.

    A copy is the same neutral (:func:`formula_identity`) through the same
    mechanism on the same peak: the same ion, so the same line of it.

    :param matched: The gated Stage A frame, carrying ``_formula_key``.
    :return: Boolean mask on the frame's index, True for a mirror row whose
        reading the target library also makes on that peak.
    """
    mirror = reference_mirror_mask(matched)
    if not mirror.any():
        return mirror
    mechanism = (
        matched["ionization_mechanism_id"].astype(str)
        if "ionization_mechanism_id" in matched.columns
        else pd.Series("", index=matched.index)
    )
    readings = list(
        zip(
            matched["sample_peak_id"].astype(str),
            matched["_formula_key"],
            mechanism,
            strict=True,
        )
    )
    library = {
        reading
        for reading, is_mirror in zip(readings, mirror, strict=True)
        if not is_mirror
    }
    return pd.Series(
        [
            bool(is_mirror) and reading in library
            for reading, is_mirror in zip(readings, mirror, strict=True)
        ],
        index=matched.index,
        dtype=bool,
    )


def _ion_keys(group: "pd.DataFrame") -> "pd.Series":
    """Each Stage A candidate's ion, as one ion is told from another
    (``utils.ion_identity``); its neutral where the frame names no ion, so a
    candidate without one is still a hypothesis of its own.

    :param group: One peak's candidates, carrying ``_formula_key``.
    :return: The keys, on the group's index.
    """
    ions = (
        group["target_ion_formula"]
        if "target_ion_formula" in group.columns
        else pd.Series(None, index=group.index, dtype=object)
    )
    return pd.Series(
        [
            ion_identity(_str_or_none(ion)) or ("", str(key))
            for ion, key in zip(ions, group["_formula_key"], strict=True)
        ],
        index=group.index,
        dtype=object,
    )


def _peak_candidates(matched: pd.DataFrame) -> Iterator[tuple]:
    """Each peak's candidates in a Stage A frame sorted by peak and rank:
    the peak, its winner (the first row) and every candidate as a frame, or
    None where the winner is the only one, which on a judging's frame is
    nearly every peak (MAS-1172). The peaks come in the order
    ``groupby("sample_peak_id", sort=False)`` gives them: the sort keeps each
    peak's rows together.
    """
    peaks = matched["sample_peak_id"].to_numpy(dtype=object)
    starts = [0, *np.flatnonzero(peaks[1:] != peaks[:-1]) + 1, len(peaks)]
    for start, end in itertools.pairwise(starts):
        if end - start == 1:
            yield peaks[start], matched.iloc[start], None
        else:
            group = matched.iloc[start:end]
            yield peaks[start], group.iloc[0], group


def _contenders(
    winner: pd.Series, group: pd.DataFrame | None, max_alternatives: int
) -> tuple[list[tuple[pd.Series, bool]], set[str], list[tuple]]:
    """What a peak's other candidates are to its winner
    (:func:`invert_matches_to_peak_assignments`).

    :param winner: The row that won the peak.
    :param group: Every candidate of the peak, the winner first; None where
        the winner is the only one, which leaves no runner, nothing past the
        cap and one reading to arbitrate.
    :param max_alternatives: Cap on stored runner-up candidates.
    :return: The runners-up, each with whether it reads the winner's own ion;
        the rival formulas the cap leaves unstored; and the readings the
        arbitration ranks, one per ion.
    """
    if group is None:
        return [], set(), [(str(winner["_formula_key"]), float(winner["_fit"]))]
    # The winner is never its own alternative. Dropping the rows that merely
    # restate it BEFORE the cap matters twice over: the duplicate never
    # reaches the inspector, and it does not burn one of the `max_alternatives`
    # slots that a genuinely different formula could have had.
    contenders = group.iloc[1:]
    rivals = contenders[~_restates_winner(contenders, winner)]
    runners = rivals.iloc[:max_alternatives] if max_alternatives else rivals.iloc[:0]
    # The rival formulas the cap leaves unstored, which the row counts
    # (`RIVALS_PAST_CAP`): a rival it does not store is one no reader can
    # see tested. The winner's own formula through another mechanism is no
    # rival, and neither is a reading of the winner's own ion, as
    # `cap_alternatives` leaves out `same_ion` entries.
    ion_keys = _ion_keys(group)
    winner_ion = ion_keys.iloc[0]
    past_cap: set[str] = set()
    if len(rivals) > len(runners):
        past_cap = (
            {
                str(key)
                for key, ion in zip(
                    rivals["_formula_key"],
                    ion_keys.loc[rivals.index],
                    strict=True,
                )
                if ion != winner_ion
            }
            - set(runners["_formula_key"])
            - {str(winner["_formula_key"])}
        )
    # The peak's candidates are its IONS (the arbitration's comment in
    # :func:`invert_matches_to_peak_assignments`).
    readings = list(
        zip(
            group["_formula_key"][~ion_keys.duplicated()],
            group["_fit"][~ion_keys.duplicated()],
            strict=True,
        )
    )
    return (
        [
            (row, ion_key == winner_ion)
            for (_, row), ion_key in zip(
                runners.iterrows(), ion_keys.loc[runners.index], strict=True
            )
        ],
        past_cap,
        readings,
    )


def base_snr_by_ion(references: pd.DataFrame) -> dict[str, float]:
    """Each ion's ``provenance.base_snr``: the signal-to-noise of the peak its
    monoisotopic line paired to, where the file carries a finite, positive one.

    The finder's ``pattern_base_snr`` by its definition, read off the same
    peak record: the S/N of the one peak a reading explains, which the search
    writes on every row of its envelope (``untargeted_rows``, an isotopologue
    a copy of its ion's row). The match frame carries each paired peak's
    ``signal_to_noise`` from the peak list the finder reads
    (``sample_inputs.load_sample_peaks``), so a reading measured here, a list's
    or a given one, records the number the search would have: the series floor
    reads it on both (``tiering.series_under_floor``).

    :param references: One monoisotopic row per ion (``monoisotopic_positions``).
    :return: The rounded S/N by ion id; an ion with none is left out.
    """
    if "signal_to_noise" not in references.columns:
        return {}
    snr = pd.to_numeric(references["signal_to_noise"], errors="coerce").to_numpy(
        dtype=float
    )
    return {
        str(ion): round(float(value), 2)
        for ion, value in zip(references["target_ion_id"], snr, strict=True)
        if np.isfinite(value) and value > 0
    }


def reference_names_by_formula(match_isotope_df: pd.DataFrame) -> dict[str, list]:
    """The reference lists' names for each formula of a Stage A frame, by
    :func:`formula_identity`: the first reference row's of the formula.

    :param match_isotope_df: The frame, or the reference rows to read.
    :return: The names by formula identity.
    """
    if REFERENCE_IDENTITIES_COL not in match_isotope_df.columns:
        return {}
    rows = match_isotope_df[reference_mirror_mask(match_isotope_df)]
    return {
        str(formula): group.iloc[0][REFERENCE_IDENTITIES_COL]
        for formula, group in rows.groupby(
            rows["target_compound_formula"].map(formula_identity)
        )
    }


def invert_matches_to_peak_assignments(
    match_isotope_df: pd.DataFrame,
    sample_item_id: str,
    peak_assignment_run_id: str,
    candidate_threshold: float,
    assigned_threshold: float,
    max_alternatives: int = 5,
    instrument: str | None = None,
    calibration: "Calibration | None | object" = _CALIBRATION_UNSET,
    reference_identities: dict[str, list] | None = None,
    spared: Iterable[str] | None = None,
) -> list[dict]:
    """Invert target-first match results into per-peak assignments (Stage A).

    The targeted matcher produces one row per target isotope with the
    sample_peak_id it hit (or a placeholder when unmatched). This groups those
    rows by peak, picks the best-scoring owner per peak (ties broken by
    smaller m/z error), and keeps the runners-up as alternatives - the
    single-owner-per-peak invariant.

    Roles: the winner is 'M0' when it is its ion's monoisotopic isotopologue -
    the M0 an isotope table counts from, the lightest peak of a bromine-rich
    cluster rather than the tallest, the labelled line of a labelled ion rather
    than the unlabelled remainder below it - otherwise 'iso_child' pointing at
    the assignment that holds the ion's M0 peak. An isotopologue is written
    only beside that assignment. One whose ion did not win its M0 peak here
    would say its peak is part of an envelope whose ion the ledger never
    commits, so it is left out and the peak goes to the untargeted stage - the
    rule that stage keeps for its own rows.

    :param match_isotope_df: Output of compute_match_isotopes enriched with
        target metadata columns (target_compound_id, target_compound_formula,
        target_ion_formula, ionization_mechanism_id).
    :param sample_item_id: Sample the peaks belong to.
    :param peak_assignment_run_id: Run the assignments belong to.
    :param candidate_threshold: Evidence threshold for the 'candidate' tier.
    :param assigned_threshold: Evidence threshold for the 'assigned' tier.
    :param max_alternatives: Cap on stored runner-up candidates per peak.
    :param instrument: Instrument class; selects the in-code calibration when ``calibration``
        is not passed. ``None`` -> uncalibrated.
    :param calibration: The confidence calibration to apply (from the D6 store). If omitted,
        falls back to the in-code registry via ``calibration_for(instrument)``; pass ``None``
        explicitly to force uncalibrated. Its ``corroboration_weights`` drive the P3 adduct
        co-occurrence fold-in on ``p_correct``.
    :param reference_identities: The lists' names by formula
        (:func:`reference_names_by_formula`), which the rows' provenance reads
        and the arbitration spares the windows, or None to read them off the frame.
    :param spared: The neutrals the arbitration spares instead, where the
        provenance names none of them: a batch's given readings, judged as a
        run's rows (``stage_elect._elect_given``).
    :return: One assignment dict per matched peak, ready for bulk insert.
    """
    if match_isotope_df.empty:
        return []

    # A peak may only be OWNED by a target isotopologue the gating accepted. The targeted
    # matcher pairs each target isotope to the nearest peak in a wide 0.5 Da search window
    # (for the legacy Match tab's ppm-error display), then `apply_match_params` zeroes
    # `sample_peak_intensity` for pairings outside the m/z tolerance and
    # `score_ions_by_fit` zeroes it for the ones the gating rejected on the line's height or
    # the intensity floor (both legs of one gating decision, see its docstring). Without this guard a trace
    # isotopologue whose real peak is absent claims whatever peak sits in that window - tens
    # to hundreds of ppm off, or below the floor the scorer treated as no peak at all, and
    # actually belonging to another compound - inheriting its ion's tier and blocking that
    # peak's correct assignment (Stage B or another target). Requiring a positive gated
    # intensity releases those peaks to the untargeted stage instead.
    matched = match_isotope_df[
        match_isotope_df["sample_peak_id"].notna()
        & (match_isotope_df["sample_peak_id"] != "")
        & (match_isotope_df["sample_peak_intensity"].fillna(0) > 0)
    ].copy()
    if matched.empty:
        return []

    # Reference identities keyed by canonical formula, drawn from the reference
    # rows in the frame. A peak's winner - target OR reference - inherits its
    # formula's identities in provenance, so a curated target keeps its
    # target_compound_id while still surfacing the known-compound name(s) that
    # share its formula (the convergence precedence: target owns the FK, reference
    # identity rides alongside).
    if reference_identities is None:
        reference_identities = reference_names_by_formula(match_isotope_df)

    # Reference isotope per ion - the monoisotopic isotopologue, the M0 an isotope
    # table counts from - used for role attribution and isotope labelling. For a
    # bromine- or chlorine-rich ion that is the lightest peak of the cluster, not
    # the most intense one. Computed over the full target set so an ion whose M0
    # went unmatched still labels its isotopologues correctly where they are
    # listed as a peak's alternatives.
    references = match_isotope_df.iloc[monoisotopic_positions(match_isotope_df)]
    main_isotope_ids = set(references["target_isotope_id"])
    main_mz_by_ion = {
        str(ion): float(mz)
        for ion, mz in zip(references["target_ion_id"], references["mz"], strict=True)
    }
    # The S/N of each ion's monoisotopic peak, which every row of its envelope
    # records as the search's rows record theirs (:func:`base_snr_by_ion`).
    snr_by_ion = base_snr_by_ion(references)

    # Arbitration (P2): rank a peak's competing candidates by evidence =
    # fit x chemical plausibility, not fit alone, so a chemically implausible formula
    # cannot win a peak on mass fit. The stored fit_score stays the pure measurement,
    # but evidence now decides the winner, the reported confidence AND the tier - the
    # three used to disagree, and a formula that won a peak on evidence could then be
    # banded as though it had fit cleanly.
    #
    # Every comparison of two candidates' formulas below is of their identities, so
    # one neutral spelled two ways is one hypothesis (:func:`formula_identity`).
    matched["_formula_key"] = (
        matched["target_compound_formula"].astype(str).map(formula_identity)
    )
    # Graded sparing the neutrals this frame's lists name, as its provenance reads them,
    # the ions left out of it included: a neighbour's, for a pool, is not the run's.
    with listed_in(reference_identities if spared is None else spared):
        plaus = {f: formula_plausibility(f) for f in matched["_formula_key"].unique()}
    matched["_plaus"] = matched["_formula_key"].map(plaus)
    # A reference list's copy of a reading the target library makes on the same
    # peak is that reading again, and the library's row owns it. The list's names
    # still ride along on it (above), but the copy never takes the line, whichever
    # of the two the matcher happened to fit a shade better.
    matched = matched[~_reference_copies(matched)].copy()
    # Calibration maps the winner's evidence to P(correct) for this instrument. None
    # when the instrument has no curated calibration (e.g. TOF) -> the assignment is
    # reported uncalibrated rather than borrowing another instrument's curve. The service
    # passes the calibration from the D6 store; falling back to the in-code registry keeps
    # direct callers (and unit tests) working unchanged.
    if calibration is _CALIBRATION_UNSET:
        calibration = calibration_for(instrument)
    matched["_fit"] = matched["match_score"].map(lambda v: _score_or_none(v) or 0.0)
    matched["_evidence"] = matched["_fit"] * matched["_plaus"]
    matched["_abs_mz_error"] = matched["match_mz_error"].abs()
    # This row sort selects the winning ROW only; confidence and ties are delegated
    # to `arbitration.arbitrate_candidates` per peak below. The selection cannot be
    # delegated because the winner has to keep the whole match row - target FKs,
    # reference identities, isotope role, mass and abundance errors - which the
    # library's (formula, fit) view cannot carry, and because mass error is the
    # domain-meaningful middle key: between two equally plausible formulas that fit
    # equally well, the closer mass is the better assignment. The formula key is last
    # so two candidates equal on all three still resolve by the data rather than by
    # whatever order the matcher happened to emit them in.
    matched = matched.sort_values(
        ["sample_peak_id", "_evidence", "_abs_mz_error", "_formula_key"],
        ascending=[True, False, True, True],
    )

    assignments: list[dict] = []
    m0_assignment_by_ion: dict[str, str] = {}
    child_assignments: list[tuple[dict, str]] = []
    # (assignment, compound_id, adduct notation) for M0 winners, for the P3 corroboration
    # post-pass (a compound seen via several adducts lifts each one's p_correct).
    m0_corroboration: list[tuple[dict, str, str]] = []

    for sample_peak_id, winner, group in _peak_candidates(matched):
        runners, past_cap, readings = _contenders(winner, group, max_alternatives)
        # Arbitration confidence and the tie flag come from the shared
        # `arbitrate_candidates`, not an inline copy - one implementation, so a fix
        # in the library reaches the engine (issue #1731). Delegating buys the two
        # behaviours the inline copy had lost: duplicate formulas are COLLAPSED
        # before normalisation (the same formula arriving via two adducts is one
        # hypothesis, not two competitors splitting their own confidence into a
        # self-tie), and the tie gap is RELATIVE to the best evidence with an
        # absolute floor, instead of one absolute gap that called nearly
        # everything below 0.1 apart a tie.
        #
        # Confidence answers "which of this peak's candidates", NOT "how good is
        # this assignment" - an uncontested peak scores 1.0 however poorly its
        # single candidate fits, because there was nothing to lose to.
        # `n_candidates` is recorded alongside it so a 1.0 earned against
        # competitors is distinguishable from a 1.0 won by default; "how good" is
        # `p_correct` (the calibrated evidence), which does not divide by the
        # field and does fall for a poor lone candidate.
        #
        # And the peak's candidates are its IONS. Two list compounds that make
        # one ion through two channels (C10H18O3 through [M+Br]-, C10H19BrO3
        # through [M-H]-) share its mass and its envelope, so the spectrum
        # cannot tell them apart and neither is the other's rival: they are
        # one hypothesis, its best reading standing for it, as the search
        # elects one reading per ion before it ranks anything. The other
        # reading stays on the row as a reading of its ion (`same_ion`).
        arbitrated = arbitrate_candidates(readings)
        winner_arbitrated = next(
            c for c in arbitrated if c.formula == str(winner["_formula_key"])
        )
        confidence = winner_arbitrated.confidence
        is_tie = winner_arbitrated.is_tie

        # The winner's evidence, rounded once here and used for both the tier and
        # the provenance the ledger displays. Two roundings of one quantity is how
        # a row ends up in the band below the percentage its own chip shows.
        evidence = round(float(winner["_evidence"]), 4)

        # Calibrated P(correct) for the winner's evidence - only when this instrument
        # has a calibration; otherwise the assignment is honestly left uncalibrated.
        # Which curve it was is the run's to record (`calibration_meta`), not each
        # row's: one curve serves a whole run.
        p_correct = (
            round(float(apply_calibration(float(winner["_evidence"]), calibration)), 4)
            if calibration is not None
            else None
        )
        alternatives = [
            {
                **_alternative_dict(
                    row,
                    reference_identities,
                    main_isotope_ids,
                    main_mz_by_ion,
                ),
                # Another reading of the winner's own ion, not a rival.
                **({"same_ion": True} if same_ion else {}),
            }
            for row, same_ion in runners
        ]

        ion_id = _str_or_none(winner.get("target_ion_id"))
        # A reference-*row* winner has synthetic target ids that must not persist as
        # FKs. Separately, any winner (target or reference) whose *formula* is in the
        # reference mirror inherits those identities in provenance.
        winner_is_reference_row = _row_reference_identities(winner) is not None
        formula_identities = reference_identities.get(str(winner["_formula_key"]))
        is_main = winner["target_isotope_id"] in main_isotope_ids
        isotope_label = (
            "M0"
            if is_main
            else _isotope_offset_label(winner["mz"], main_mz_by_ion.get(ion_id))
        )

        assignment = {
            "peak_assignment_id": gen_id(32),
            "peak_assignment_run_id": peak_assignment_run_id,
            "sample_item_id": sample_item_id,
            "sample_peak_id": str(sample_peak_id),
            "sample_peak_mz": float(winner["sample_peak_mz"]),
            "sample_peak_intensity": float(winner["sample_peak_intensity"]),
            "sample_peak_tof": _float_or_none(winner.get("sample_peak_tof")),
            "role": ROLE_M0 if is_main else ROLE_ISO_CHILD,
            "assigned_formula": _str_or_none(winner.get("target_compound_formula")),
            "ion_formula": _str_or_none(winner.get("target_ion_formula")),
            "ionization_mechanism_id": _str_or_none(
                winner.get("ionization_mechanism_id")
            ),
            "isotope_label": isotope_label,
            "isotope_formula": fit_isotope_formula(
                winner.get("target_isotope_formula")
            ),
            "source": SOURCE_DATABASE,
            "fit_score": _score_or_none(winner["match_score"]),
            "mz_error_ppm": _float_or_none(winner["match_mz_error"]),
            "abundance_error": _float_or_none(winner["match_abundance_error"]),
            # Tiered on the evidence this peak was WON with, not on the fit alone:
            # the same product that beat the runners-up above decides which band
            # the winner lands in, so a formula that only won because nothing more
            # plausible competed cannot also claim the top tier on mass fit.
            #
            # The ROUNDED value, which is also what provenance records and the
            # ledger shows beside the tier. Tiering the full-precision product
            # instead would put a row reading 0.7499996 into the band below the
            # 75% its own chip displays.
            "tier": tier_for_evidence(
                evidence,
                candidate_threshold=candidate_threshold,
                assigned_threshold=assigned_threshold,
            ),
            "target_compound_id": _str_or_none(winner.get("target_compound_id")),
            # A reference-row winner carries only a synthetic ion id (for in-run
            # grouping), never persisted as a dangling FK; a target winner keeps its.
            "target_ion_id": None if winner_is_reference_row else ion_id,
            "owner_peak_assignment_id": None,
            "alternatives": alternatives or None,
            "provenance": {
                "confidence": round(confidence, 4),
                # How many DISTINCT formulas the confidence was normalised across
                # (duplicate arrivals of one formula collapse); 1 means the peak
                # was uncontested and the 1.0 above was won by default.
                "n_candidates": int(len(arbitrated)),
                # ...and how many of them the evidence could not SEPARATE, which
                # is the different question: a peak with nine candidates whose
                # winner clears them all is not the same peak as one with three
                # the evidence ranks equally. Read off the arbitration above
                # rather than competed again.
                #
                # On the MAIN row only. This loop writes one provenance blob for
                # every row of a winner's envelope, and an isotopologue was never
                # searched - it is a line predicted from the winner and matched,
                # so the peak's candidate count is not a measurement of it. The
                # untargeted stage drops it from a child for the same reason
                # (`finder.process_isotopes`), and the schema says an isotopologue
                # carries none.
                #
                # `around` cannot change the number HERE and is passed anyway:
                # the row sort above orders by `_evidence`, which is the same
                # product the arbitration ranks on, so this stage's winner is
                # always the arbitration's top and the anchored count is the top
                # tie set by construction. It matters in the untargeted stage,
                # where the finder ranks on the fit alone. Passing it keeps the
                # count anchored on what the row commits if this selection ever
                # stops agreeing - it is not pinned by a test, because no input
                # can make the two disagree while that sort key stands.
                **(
                    {
                        CANDIDATE_DENSITY: density_of(
                            arbitrated, around=str(winner["_formula_key"])
                        )
                    }
                    if is_main
                    else {}
                ),
                "plausibility": round(float(winner["_plaus"]), 4),
                "evidence": evidence,
                "is_tie": is_tie,
                **({RIVALS_PAST_CAP: len(past_cap)} if past_cap else {}),
                # The fit-score generation this evidence is on. Snapshotted here because
                # a verification label is only interpretable against the scoring that
                # produced it (see AssignmentVerification.score_version).
                "score_version": SCORE_VERSION,
                # P(correct) is the calibrated probability; null when uncalibrated,
                # so the UI can show "uncalibrated" instead of a fabricated number.
                # The curve it was read off is on the run; the detail read folds
                # it back in here as `calibrated` / `calibration`.
                "p_correct": p_correct,
                # One-to-many known-compound identities for a database-sourced peak
                # whose formula is in the reference mirror (name/source/license),
                # attached whether the target library or the reference set won it.
                **(
                    {"reference_identities": formula_identities}
                    if formula_identities
                    else {}
                ),
                **({"base_snr": snr_by_ion[ion_id]} if ion_id in snr_by_ion else {}),
            },
        }
        assignments.append(assignment)

        if not is_main:
            child_assignments.append((assignment, ion_id))
        elif ion_id is not None:
            m0_assignment_by_ion[ion_id] = assignment["peak_assignment_id"]
            compound_id = _str_or_none(winner.get("target_compound_id"))
            notation = _str_or_none(winner.get("ionization_mechanism"))
            if compound_id and notation:
                m0_corroboration.append((assignment, compound_id, notation))

    # Attribute each isotopologue to its ion's M0 assignment, and leave out the
    # ones whose ion did not win its M0 peak in this run: their peaks go to the
    # untargeted stage. Settled after the loop, because an ion's M0 peak may be
    # decided after its isotopologue's.
    orphaned: set[str] = set()
    for assignment, ion_id in child_assignments:
        owner = m0_assignment_by_ion.get(ion_id)
        if owner is None:
            orphaned.add(assignment["peak_assignment_id"])
        else:
            assignment["owner_peak_assignment_id"] = owner
    if orphaned:
        assignments = [
            assignment
            for assignment in assignments
            if assignment["peak_assignment_id"] not in orphaned
        ]
        runtime.logger.info(
            f"Stage A: {len(orphaned)} isotopologue rows whose ion did not win its "
            f"monoisotopic peak were not written; their peaks go to the untargeted "
            f"stage."
        )

    # P3 corroboration: fold co-occurring adducts of the same compound into p_correct.
    if calibration is not None:
        _fold_adduct_corroboration(m0_corroboration, calibration.corroboration_weights)

    return assignments


def _fold_adduct_corroboration(
    m0_items: list[tuple[dict, str, str]],
    weights: "dict | None",
    tier_of: Callable[[dict], str] | None = None,
) -> None:
    """Fold adduct co-occurrence into each M0 winner's ``p_correct`` in place (P3).

    A compound assigned via several confident adducts corroborates each of them: for each winner
    we add the measured log-odds of the OTHER adducts its compound was seen via (see
    ``apply_corroboration``). Only confident (assigned/candidate) winners count toward the
    co-occurrence set, so a low-confidence sibling can't manufacture corroboration. No-op when the
    calibration carries no weights. Records the co-occurrence + boost in provenance for the UI.

    ``tier_of`` reads the tier a winner counts at; left out, the tier it was built at, which is
    the band its evidence earned (:func:`read_p_correct_again` passes that band at the moved
    evidence)."""
    if not weights or not m0_items:
        return
    # Keyed by mechanism once for the fold rather than once per winner.
    weights = corroboration_by_mechanism(weights)
    tier_of = tier_of or (lambda assignment: assignment["tier"])
    adducts_by_compound: dict[str, set[str]] = {}
    for assignment, compound_id, notation in m0_items:
        if tier_of(assignment) in (TIER_ASSIGNED, TIER_CANDIDATE):
            adducts_by_compound.setdefault(compound_id, set()).add(notation)
    for assignment, compound_id, notation in m0_items:
        all_adducts = adducts_by_compound.get(compound_id, set())
        others = all_adducts - {notation}
        if not others:
            continue
        prov = assignment["provenance"]
        p0 = prov.get("p_correct")
        p1 = apply_corroboration(p0, sorted(others), weights)
        prov["p_correct"] = round(p1, 4) if p1 is not None else None
        prov["corroboration"] = {
            "adducts": sorted(all_adducts),
            "n_adducts": len(all_adducts),
            "boost": round(p1 - p0, 4) if (p0 is not None and p1 is not None) else None,
        }


def read_p_correct_again(
    rows: list[dict],
    moved_ids: set[str],
    calibration: Calibration,
    notation_by_mechanism: dict[str, str],
    *,
    candidate_threshold: float,
    assigned_threshold: float,
) -> int:
    """Read the rows' ``p_correct`` again where a re-score moved their
    evidence, in place, as Stage A reads it
    (:func:`invert_matches_to_peak_assignments`), the one stage that writes
    one.

    A moved row's ``p_correct`` is the curve's at its new evidence. The adduct
    corroboration is then folded again over every monoisotopic row of each
    compound a moved row names (:func:`_fold_adduct_corroboration`), each one
    counting at the band its evidence now earns, as Stage A counts it at the
    band it was built at: a sibling that fell out of the confident bands no
    longer corroborates, and one that rose into them does. A row of another
    compound keeps its number as Stage A wrote it.

    :param rows: The run's rows.
    :param moved_ids: The rows whose evidence the re-score moved.
    :param calibration: The curve Stage A read the rows' ``p_correct`` off.
    :param notation_by_mechanism: The notation each mechanism's adduct was
        folded under, as Stage A's frame names it.
    :param candidate_threshold: The run's candidate band.
    :param assigned_threshold: The run's assigned band.
    :return: How many rows took a new ``p_correct``.
    """
    stage_a = [
        row
        for row in rows
        if row.get("role") in (ROLE_M0, ROLE_ISO_CHILD)
        and isinstance(row.get("provenance"), dict)
        and row["provenance"].get("p_correct") is not None
        and row["provenance"].get("evidence") is not None
    ]

    def compound(row: dict) -> str | None:
        return _str_or_none(row.get("target_compound_id"))

    touched = {
        compound(row)
        for row in stage_a
        if str(row.get("peak_assignment_id")) in moved_ids
        and row["role"] == ROLE_M0
        and compound(row) is not None
    }
    read: list[dict] = []
    folded: list[tuple[dict, str, str]] = []
    for row in stage_a:
        moved = str(row.get("peak_assignment_id")) in moved_ids
        refold = row["role"] == ROLE_M0 and compound(row) in touched
        if not (moved or refold):
            continue
        provenance = row["provenance"]
        provenance["p_correct"] = round(
            float(apply_calibration(float(provenance["evidence"]), calibration)), 4
        )
        provenance.pop("corroboration", None)
        read.append(row)
        notation = notation_by_mechanism.get(str(row.get("ionization_mechanism_id")))
        if refold and notation:
            folded.append((row, str(compound(row)), notation))

    def earned(row: dict) -> str:
        return tier_for_evidence(
            float(row["provenance"]["evidence"]),
            candidate_threshold=candidate_threshold,
            assigned_threshold=assigned_threshold,
        )

    _fold_adduct_corroboration(folded, calibration.corroboration_weights, earned)
    return len(read)


def build_unassigned_assignments(
    peaks_df: pd.DataFrame,
    sample_item_id: str,
    peak_assignment_run_id: str,
    records: dict[str, dict] | None = None,
) -> list[dict]:
    """Build placeholder rows for peaks no stage explained.

    Every observed peak gets exactly one row per run; peaks left over after
    Stage A and Stage B are persisted with role/tier 'unassigned' so the
    ledger is complete and queryable.

    :param peaks_df: DataFrame with sample_peak_id, mz, and intensity columns.
    :param records: Why each peak has no formula, by its id
        (``unexplained.explain_peaks``), kept on its row under
        ``provenance.unexplained``. A peak with none keeps no provenance.
    """
    records = records or {}
    return [
        {
            "peak_assignment_id": gen_id(32),
            "peak_assignment_run_id": peak_assignment_run_id,
            "sample_item_id": sample_item_id,
            "sample_peak_id": str(row.sample_peak_id),
            "sample_peak_mz": float(row.mz),
            "sample_peak_intensity": float(row.intensity),
            "sample_peak_tof": None,
            "role": ROLE_UNASSIGNED,
            "assigned_formula": None,
            "ion_formula": None,
            "ionization_mechanism_id": None,
            "isotope_label": None,
            "isotope_formula": None,
            "source": None,
            "fit_score": None,
            "mz_error_ppm": None,
            "abundance_error": None,
            "tier": TIER_UNASSIGNED,
            "target_compound_id": None,
            "target_ion_id": None,
            "owner_peak_assignment_id": None,
            "alternatives": None,
            "provenance": (
                None
                if str(row.sample_peak_id) not in records
                else {UNEXPLAINED: records[str(row.sample_peak_id)]}
            ),
        }
        for row in peaks_df.itertuples(index=False)
    ]


__all__ = [
    "CORROBORATED_BY_ISOTOPOLOGUE",
    "CORROBORATED_BY_LIST",
    "CORROBORATED_BY_SECOND_CHANNEL",
    "CORROBORATION_RULE",
    "DISPLACED_BY_CLAIM",
    "DISPLACED_BY_RIVAL",
    "GRID_RIVALS",
    "GRID_RIVALS_KEPT",
    "ISOTOPE_FORMULA_LENGTH",
    "LIST_PRIOR_WEIGHT",
    "LIST_READING",
    "LIST_READING_RULE",
    "ListElection",
    "ListedIon",
    "MEASURED_SHORTLIST",
    "PARTNER_ANY_CHANNEL",
    "PARTNER_MODE_CHANNELS",
    "PARTNER_RULE",
    "RIVALS_PAST_CAP",
    "SEARCH_READING_RULE",
    "SHOWN_TIERS",
    "SNR_RANK_MIN_PEAKS",
    "STAGE_A_FIT_MIN_IONS",
    "SecondChannelRule",
    "base_snr_by_ion",
    "build_unassigned_assignments",
    "calibration_meta",
    "cap_alternatives",
    "cap_second_channel",
    "drop_ions_claimed_elsewhere",
    "evidence_for",
    "fit_isotope_formula",
    "invert_matches_to_peak_assignments",
    "is_reference_mirror_row",
    "is_target_library_row",
    "line_heights_within",
    "list_readings",
    "listed_formula_identities",
    "listed_ions",
    "measurement_model_record",
    "named_by_a_list",
    "pattern_scoring_for",
    "plausibility_for",
    "read_p_correct_again",
    "reading_as_alternative",
    "record_displaced_list_readings",
    "record_grid_rivals",
    "record_same_ion_readings",
    "record_stage_a_same_ion_readings",
    "reference_mirror_mask",
    "reference_names_by_formula",
    "sample_mass_accuracy",
    "score_frame_at",
    "score_ions_by_fit",
    "scoring_snapshot",
    "settle_list_election",
    "shows_molecule",
    "signal_to_noise_snapshot",
    "target_library_rows",
    "tier_for_evidence",
    "tier_under_ceiling",
    "untargeted_targets",
    "ReagentOffset",
    "SampleMassAccuracy",
    "TIER_BELOW_ASSIGNABILITY",
]
