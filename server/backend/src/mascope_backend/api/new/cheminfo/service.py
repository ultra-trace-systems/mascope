import asyncio
import math
import threading
from collections.abc import Awaitable, Callable

import numpy as np
import pandas as pd
from sqlalchemy import select

from mascope_backend.api.controllers.match.aggregate.sample.match_aggregate_sample_controller import (
    aggregate_sample_match_compounds,
)
from mascope_backend.api.controllers.match.lib.match_score_v2 import (
    ion_score_v2,
    ion_scores_v2,
)
from mascope_backend.api.lib.api_features import (
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.api.new.cheminfo.config import cheminfo_config
from mascope_backend.api.new.cheminfo.match_results import save_match_result
from mascope_backend.api.new.cheminfo.utils import (
    to_custom_element_format,
    to_explicit_isotope_format,
)
from mascope_backend.api.new.match.params.lib import default_match_params
from mascope_backend.api.new.peak_assignments.config import (
    PeakAssignmentConfig,
    peak_assignment_enabled,
)
from mascope_backend.api.new.peak_assignments.engine import (
    evidence_for,
    tier_for_evidence,
)
from mascope_backend.api.new.reference import service as reference_service
from mascope_backend.db import (
    IonizationMechanism,
    async_session,
)
from mascope_backend.runtime import runtime
from mascope_match.params import BaseMatchParams
from mascope_tools.composition import CompositionSearchConfig
from mascope_tools.composition.exceptions import CompositionSearchStopped
from mascope_tools.composition.finder import find_compositions
from mascope_tools.composition.heuristic_filter import formula_plausibility
from mascope_tools.composition.utils import (
    normalize_formula_with_isotopes,
    parse_composition,
    parse_ionization,
    to_hill_order,
)


# One composition search at a time per worker, the others waiting here on the
# event loop. The walk is CPU-bound Python: two at once in one process share the
# interpreter and finish no sooner than one after the other, and searches let
# into the thread pool freely could take every thread the filestore reads need.
_composition_search_lock = asyncio.Lock()

# The status of an answer to a client that is no longer there to read it: nginx's
# "client closed request". It reaches the access log only.
_CLIENT_CLOSED_REQUEST = 499

# Columns ion_score_v2 needs on a candidate's isotope frame.
_FIT_COLS = frozenset({"relative_abundance", "match_mz_error", "sample_peak_intensity"})

# The matcher's m/z tolerance is a hard accept/reject window around the sample's
# mass-error distribution; the fit score wants that distribution's Gaussian width.
# Reading the tolerance as a ~3 sigma window turns the instrument defaults (5 ppm
# Orbitrap, 15 ppm TOF) into ~1.7 / ~5 ppm, both inside the ranges score_pattern_v2
# documents for those instrument classes.
_TOLERANCE_SIGMA_DIVISOR = 3.0


def _instrument_sigma_ppm(match_params: BaseMatchParams | None) -> float | None:
    """The mass-accuracy sigma (ppm) the fit score should use for this sample.

    The fit score's mass term is ``exp(-0.5 * (ppm / sigma)^2)``, so sigma has to be
    the *instrument's* mass accuracy. Stage A can fit it from the data
    (`fit_sample_mass_accuracy` over every isotopologue the target library matched
    across the whole spectrum - hundreds of independent anchors), but this search
    cannot: its rows are the candidates for ONE m/z, and they are spread over
    +/- ``mz_precision`` of that peak by construction. A sigma fitted from them would
    measure the search window rather than the instrument - with a 30 ppm window the
    mass term goes near-uniform and every candidate scores alike on mass, which is the
    opposite of what rescoring the search is for.

    So it comes from the instrument instead. ``match_params`` is resolved per sample
    from the sample's instrument (or supplied by the caller), and its ``mz_tolerance``
    is the accept/reject window around the same error distribution the fit score
    models.

    :param match_params: Effective match parameters for the sample being searched.
    :return: Sigma in ppm, or None when no usable tolerance is available - which makes
        the caller report no fit score at all. That is deliberate: ``score_pattern_v2``
        falls back to an Orbitrap-only 2.0 ppm when sigma is None, which would collapse
        every candidate's score on a TOF sample, and a missing measurement is more
        honest than a systematically wrong one.
    """
    tolerance = getattr(match_params, "mz_tolerance", None)
    if tolerance is None:
        return None
    try:
        tolerance = float(tolerance)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(tolerance) or tolerance <= 0.0:
        return None
    return tolerance / _TOLERANCE_SIGMA_DIVISOR


def _fit_scores(results: list[dict], sigma: float) -> list[float | None]:
    """Each candidate's fit, ``ion_score_v2`` over its isotope envelope.

    The candidates are scored together, in one ``ion_scores_v2`` call over their
    envelopes laid end to end. A candidate with no isotopes, or whose isotopes
    lack a column the fit reads, has no fit, as it had when scored alone. Should
    the call over all of them fail, each is scored alone, so one bad candidate
    costs only its own fit: scoring must never break the search response.

    :param results: The candidates, each with its isotopes as ``children``.
    :param sigma: The instrument's mass-accuracy sigma (`_instrument_sigma_ppm`).
    :return: One fit or None per candidate, in their order.
    """
    scorable = [
        index
        for index, entry in enumerate(results)
        if _FIT_COLS.issubset({key for iso in entry.get("children", []) for key in iso})
    ]
    fits: list[float | None] = [None] * len(results)
    if not scorable:
        return fits
    frame = pd.DataFrame(
        [
            {**iso, "_candidate": index}
            for index in scorable
            for iso in results[index]["children"]
        ]
    )
    try:
        scores = ion_scores_v2(frame, "_candidate", sigma_ppm=sigma)
        for index, fit in (
            scores.groupby(frame["_candidate"], sort=False).first().items()
        ):
            fits[index] = fit
    except Exception:
        for index in scorable:
            try:
                fits[index] = ion_score_v2(
                    pd.DataFrame(results[index]["children"]), sigma_ppm=sigma
                )
            except Exception:
                fits[index] = None
    return fits


def _annotate_assignment_scores(
    results: list[dict], match_params: BaseMatchParams | None
) -> None:
    """Attach fit_score (v2), plausibility, evidence and tier to each candidate.

    Harmonizes the on-demand composition search with the peak-centric assignment
    engine: the fit is computed exactly as Stage A scores an ion (ion_score_v2
    over the candidate's isotope envelope), the plausibility is the graded Seven
    Golden Rules score, evidence is their product, and the tier comes off that
    evidence under the same bands -- so the search reports the same measurements,
    in the same currency, as a committed assignment instead of the legacy match
    score. Mutates in place.

    Two inputs Stage A fits from the whole spectrum cannot be fitted here, because
    every row belongs to the same single m/z:

    - the mass-accuracy sigma comes from the instrument (`_instrument_sigma_ppm`);
      when it cannot be determined the annotation is skipped entirely, leaving the
      response in its unscored shape rather than reporting a misleading score;
    - no fitted offset (``mu``) is subtracted - the only estimate available would be
      the median of the same window-bound errors, i.e. the window's centre.

    Every candidate is scored in one call (`_fit_scores`).
    """
    if not results:
        return
    sigma = _instrument_sigma_ppm(match_params)
    if sigma is None:
        return
    all_isotopes = [iso for entry in results for iso in entry.get("children", [])]
    if not all_isotopes:
        return
    if not _FIT_COLS.issubset(pd.DataFrame(all_isotopes).columns):
        return

    fits = _fit_scores(results, sigma)
    cfg = PeakAssignmentConfig()
    for entry, fit in zip(results, fits):
        fit = float(fit) if fit is not None and np.isfinite(fit) else None
        entry["fit_score"] = round(fit, 4) if fit is not None else None
        formula = (entry.get("cheminfo") or {}).get("target_compound_formula")
        entry["plausibility"] = (
            round(float(formula_plausibility(formula)), 4) if formula else None
        )
        # Tiered on evidence, as a committed assignment is: the point of scoring the
        # search the way the engine scores a run is that a candidate's tier here
        # predicts the tier it would carry once assigned, and a chemically
        # implausible candidate must not read 'assigned' in the preview only to be
        # demoted the moment it is committed.
        entry["evidence"] = evidence_for(fit, formula)
        entry["tier"] = tier_for_evidence(
            entry["evidence"],
            candidate_threshold=cfg.candidate_threshold,
            assigned_threshold=cfg.assigned_threshold,
        )


def _one_reading_per_ion(readings: list[tuple[dict, bool]]) -> list[dict]:
    """One result per compound and mechanism, the closest in mass.

    A compound can reach one search twice under one mechanism: the finder reads
    the peak as its 13C line, and a formula range holding ``[13C]0-1`` finds the
    labelled formula, which is reported as the same compound at the same line.
    The two are one ion; matched against the sample they would be scored twice
    and listed twice. On a tie the finder's reading at the line is kept: it is
    the compound's own formula, where the labelled one's unsaturation counts its
    [13C] as no carbon at all.

    :param readings: The mapped results, in the finder's order, each with
        whether the finder read it at another line than the monoisotopic one.
    :return: The results kept, in the same order.
    """
    best: dict[tuple, tuple[tuple, int]] = {}
    for index, (result, at_a_line) in enumerate(readings):
        key = (
            result["target_compound_formula"],
            result["ionization_mechanism"]["ionization_mechanism_id"],
        )
        rank = (round(abs(result["target_isotope_mz_error_ppm"]), 4), not at_a_line)
        if key not in best or rank < best[key][0]:
            best[key] = (rank, index)
    kept = {index for _, index in best.values()}
    return [result for index, (result, _) in enumerate(readings) if index in kept]


async def _search_compositions(
    mz: float,
    config: CompositionSearchConfig,
    isotopologue_floor: float | None,
    client_gone: Callable[[], Awaitable[None]] | None,
) -> list[dict]:
    """Run the composition finder off the event loop, when its turn comes.

    The search ends early when its client goes away or the call is cancelled. A
    search whose client left while it waited ends as soon as it starts.

    :param mz: The m/z searched.
    :param config: The search's configuration.
    :param isotopologue_floor: See `find_compositions`.
    :param client_gone: Returns once nobody waits for the answer. None for a
        search with no client to lose, which runs to its end.
    :raises ApiException: (499) The client went away before the search ended.
    :return: The finder's results.
    """
    stop = threading.Event()

    async def stop_when_gone() -> None:
        await client_gone()
        stop.set()

    watch = asyncio.create_task(stop_when_gone()) if client_gone else None
    try:
        async with _composition_search_lock:
            return await asyncio.to_thread(
                find_compositions,
                mz,
                config,
                isotopologue_floor=isotopologue_floor,
                should_stop=stop.is_set,
            )
    except CompositionSearchStopped as e:
        raise ApiException(
            "The composition search was stopped: its request was closed",
            tech_message=None,
            status_code=_CLIENT_CLOSED_REQUEST,
        ) from e
    finally:
        # A cancelled call leaves its thread running; this is what ends it.
        stop.set()
        if watch is not None:
            watch.cancel()


@api_controller()
async def retrieve_compositions_by_mz(
    mz: float,
    ionization_mechanism_ids: list[str],
    mz_precision: float = cheminfo_config.DEFAULT_MZ_PRECISION,
    formula_ranges: str = cheminfo_config.DEFAULT_FORMULA_RANGE,
    known_only: bool = False,
    isotopologues: bool = False,
    client_gone: Callable[[], Awaitable[None]] | None = None,
) -> dict:
    """
    Find molecular compositions for a given m/z value using Mascope Tools.

    Steps:
    - Fetch ionization mechanisms from database
    - Convert custom element notation to explicit isotope notation for Mascope Tools,
      e.g. "^N" to "[15N]"
    - Run local composition search via Mascope Tools
    - Map results to the expected response format
      + Explicit isotope formats in formulas are reverted back to custom element format
        e.g. "[15N]" to "^N"
    - Annotate each result with known reference compounds sharing its formula
      (name, structure, source, license), when the reference mirror is in play -
      see `_annotate_with_reference` for when that is. Purely additive - the de
      novo scoring is untouched.

    NOTE: Conversion between custom element notation and explicit isotope notation is only a
    best guess. E.g. "[15N]" will always be converted to "^N" even if the user intended to refer to
    the explicit isotope itself.

    :param mz: The m/z value to search for
    :type mz: float
    :param mz_precision: The tolerance for m/z matching in ppm
    :type mz_precision: float
    :param formula_ranges: Formula ranges permitted in the results
    :type formula_ranges: str
    :param ionization_mechanism_ids: List of ionization mechanism IDs to query against
    :type ionization_mechanism_ids: None | list[str]
    :param known_only: When True, keep only results whose formula matches a known
        reference compound - the suspect-screening prior. Defaults to False.
    :type known_only: bool
    :param isotopologues: When True, the m/z may be any line of a candidate's
        ion at least ``cheminfo_config.ISOTOPOLOGUE_FLOOR`` of its brightest,
        not only its monoisotopic line. Defaults to False, the search as it
        always was.
    :type isotopologues: bool
    :param client_gone: Returns once the client that asked has gone away, which
        ends the search. None when there is no such client.
    :type client_gone: None | Callable[[], Awaitable[None]]
    :return: Metadata and a result array of records containing the following fields:
        - target_compound_formula
        - target_compound_unsaturation
        - ionization_mechanism
        - target_isotope_mz (the m/z of the line the result was read at - with
          `isotopologues`, not always the monoisotopic one)
        - target_isotope_mz_error_ppm (against that line)
        - known_compounds (list of matching reference-database identities; present
          only when the reference mirror is consulted, see `_annotate_with_reference`)
    :rtype: dict
    """
    # Fetch ionization mechanisms from database
    async with async_session() as session:
        result = await session.execute(
            select(IonizationMechanism).filter(
                IonizationMechanism.ionization_mechanism_id.in_(
                    ionization_mechanism_ids
                )
            )
        )
        found = result.scalars().all()
        if len(found) == 0:
            raise ValueError(
                f"No ionization mechanisms found with the provided IDs: {ionization_mechanism_ids}"
            )
        # Every mechanism is searched at its own mass: a multimer, a charge
        # above one and a neutral loss among them.
        all_ionization_mechanisms = list(found)
        ionization_mechanisms = [
            i.ionization_mechanism for i in all_ionization_mechanisms
        ]

    # Convert custom element notation to explicit isotope notation
    # for both formula ranges and ionization mechanisms
    formula_ranges, _ = to_explicit_isotope_format(formula_ranges)
    explicit_ionizations = [
        to_explicit_isotope_format(i)[0] for i in ionization_mechanisms
    ]
    # Map explicit ionization notation back to DB mechanism objects
    explicit_to_db_mech = dict(zip(explicit_ionizations, all_ionization_mechanisms))

    # Build composition search config and run local composition finder
    config = CompositionSearchConfig(
        ionizations=",".join(explicit_ionizations),
        mass_range_ppm=mz_precision,
        element_count_ranges=formula_ranges,
        use_unsaturation=True,
        min_unsaturation=-1000.0,
        max_unsaturation=10000.0,
        max_result_rows=1000,
    )
    composition_results = await _search_compositions(
        mz,
        config,
        isotopologue_floor=(
            cheminfo_config.ISOTOPOLOGUE_FLOOR if isotopologues else None
        ),
        client_gone=client_gone,
    )

    # Map Mascope Tools results to the expected response format, each with
    # whether the finder read it at another line of its ion
    readings = []
    for raw in composition_results:
        try:
            # Convert explicit isotope notation back to custom element
            # notation and re-normalize to Hill order
            formula = to_custom_element_format(raw["formula"])
            formula = to_hill_order(
                parse_composition(normalize_formula_with_isotopes(formula))
            )

            # Find matching ionization mechanism from database.
            # Results use explicit isotope notation (e.g. [M+[15N]O3]-)
            ion_mech_str = raw.get("ionization_mechanism", "")
            db_mech = explicit_to_db_mech.get(ion_mech_str)
            if not db_mech:
                # INFO per result row: fires inside the composition loop
                runtime.logger.info(
                    f"No matching DB ionization mechanism "
                    f"for '{ion_mech_str}', skipping result"
                )
                continue

            # Compute theoretical ion m/z from neutral mass
            # and ionization mechanism - its molecules, species and loss over
            # its charge - unless the finder read the m/z as another line of
            # the ion, whose m/z it reports
            ion_mech = parse_ionization(ion_mech_str)
            neutral_mass = raw["neutral_mass"]
            theoretical_mz = raw.get("isotope_mz", ion_mech.ion_mz(neutral_mass))

            result = {
                "sample_peak_mz": mz,
                "target_compound_formula": formula,
                "target_compound_unsaturation": raw.get("unsaturation"),
                "ionization_mechanism": db_mech.to_dict(),
                "target_isotope_mz": theoretical_mz,
                "target_isotope_mz_error_ppm": raw["composition_error_ppm"],
            }
            readings.append((result, "isotope_mz" in raw))
        except Exception:
            runtime.logger.exception(f"Error processing result {raw}")
            # Skip malformed results rather than failing
            continue

    results = (
        _one_reading_per_ion(readings)
        if isotopologues
        else [result for result, _ in readings]
    )

    results = await _annotate_with_reference(results, known_only=known_only)

    # Return formatted response
    total_results = len(results)
    return {
        "message": f"Retrieved {total_results} composition results for m/z query",
        "results": total_results,
        "total": total_results,
        "data": results,
    }


# A missing or unmigrated reference mirror is a deployment state, not a per-request
# event: warning about it on every search would turn one misconfiguration into log
# spam. Warn the first time and stay quiet afterwards.
_reference_lookup_warned = False


async def _annotate_with_reference(results: list[dict], known_only: bool) -> list[dict]:
    """Attach ``known_compounds`` to each result from the reference mirror.

    Only when the mirror is actually in play. The reference mirror is a subsystem of
    its own, and this composition search long predates it, so consulting it
    unconditionally would change the response shape (a new ``known_compounds`` key)
    and cost a second session plus an ``IN`` query for every existing SDK client that
    never asked for identities. Two things put it in play:

    - ``known_only`` - the suspect-screening prior, an explicit per-call opt-in that
      cannot be honoured without the lookup;
    - ``peak_assignment_enabled()`` - the deployment has opted into the peak-centric
      surfaces, which is where reference identities are read.

    With neither, the results are returned exactly as they were built, so a
    deployment that opted out sees the pre-feature response and a deployment with no
    reference data loaded pays nothing for it.

    Batches all result formulas into a single indexed lookup. On any failure the
    results are returned with an empty ``known_compounds`` so annotation can never
    break composition search - which means a ``known_only`` search against a broken
    or unmigrated mirror reports nothing rather than claiming unverified identities.

    :param results: Composition results, each carrying ``target_compound_formula``.
    :param known_only: Drop results with no known-compound match when True.
    :return: The results with ``known_compounds`` attached (and filtered if asked),
        or unchanged when the mirror is not consulted.
    """
    global _reference_lookup_warned

    if not results:
        return results
    if not (known_only or peak_assignment_enabled()):
        return results

    formulas = [r["target_compound_formula"] for r in results]
    try:
        annotations = await reference_service.annotate_formulas(formulas)
    except Exception as e:
        if not _reference_lookup_warned:
            _reference_lookup_warned = True
            runtime.logger.warning(
                f"Reference annotation skipped (further occurrences silent): {e}"
            )
        annotations = {}

    annotated = []
    for result in results:
        known = annotations.get(result["target_compound_formula"], [])
        if known_only and not known:
            continue
        annotated.append({**result, "known_compounds": known})
    return annotated


# The fields of a matched candidate the composition search pane reads
# (PanePeakSearch.vue and searchHit.js), which are all a match search returns.
# A candidate is built from the matched ion and every isotope line matching
# computed for it - ids, filter parameters, peak intensities and noise included -
# and a pattern runs to tens of lines, so the fields the pane never reads were
# most of what the search sent. A field the pane starts reading has to be named
# here.
_PANE_CANDIDATE_FIELDS = (
    "target_compound_formula",
    "target_ion_formula",
    "ionization_mechanism_id",
    # The legacy score, which the pane shows while peak assignment is off.
    "match_score",
    "match_category",
    "alarming",
    # The peak-centric scores (`_annotate_assignment_scores`).
    "fit_score",
    "plausibility",
    "evidence",
    "tier",
    # The tier chip's provenance line. The search sets none today, but the pane
    # passes it on, so a hit that carries one keeps it.
    "source",
)
_PANE_CHEMINFO_FIELDS = (
    "target_compound_unsaturation",
    "target_isotope_mz",
    "target_isotope_mz_error_ppm",
)
_PANE_MECHANISM_FIELDS = ("ionization_mechanism_id", "ionization_mechanism")
_PANE_KNOWN_COMPOUND_FIELDS = ("name", "source")
_PANE_ISOTOPE_FIELDS = (
    "target_isotope_formula",
    "mz",
    "relative_abundance",
    "sample_peak_mz",
    "match_mz_error",
    "match_score",
    "match_category",
    "alarming",
)


def _pick(record: dict, fields: tuple[str, ...]) -> dict:
    """The named fields of a record, of those it has."""
    return {field: record[field] for field in fields if field in record}


def _for_the_pane(candidate: dict) -> dict:
    """A matched candidate cut down to the fields the search pane reads.

    Every isotope line is kept - the pane lists them all under an expanded
    candidate - and so are the absent keys' absences: ``known_compounds`` is
    there only when the reference mirror was consulted, and the peak-centric
    scores only when the search was scored with them.

    :param candidate: A matched candidate as `match_compositions_by_mz` builds it.
    :type candidate: dict
    :return: The same candidate, with only the fields the pane reads.
    :rtype: dict
    """
    cheminfo = candidate.get("cheminfo") or {}
    pane_cheminfo = _pick(cheminfo, _PANE_CHEMINFO_FIELDS)
    if "ionization_mechanism" in cheminfo:
        pane_cheminfo["ionization_mechanism"] = _pick(
            cheminfo["ionization_mechanism"] or {}, _PANE_MECHANISM_FIELDS
        )
    if "known_compounds" in cheminfo:
        pane_cheminfo["known_compounds"] = [
            _pick(known, _PANE_KNOWN_COMPOUND_FIELDS)
            for known in cheminfo["known_compounds"]
        ]
    return {
        **_pick(candidate, _PANE_CANDIDATE_FIELDS),
        "cheminfo": pane_cheminfo,
        "children": [
            _pick(isotope, _PANE_ISOTOPE_FIELDS)
            for isotope in candidate.get("children", [])
        ],
    }


def _best_first(score) -> tuple[bool, float]:
    """Sort key for a score, best first and a missing one after every score."""
    missing = score is None or (isinstance(score, float) and math.isnan(score))
    return (missing, 0.0 if missing else -score)


def _best_candidates(candidates: list[dict], score_key: str, limit: int) -> list[dict]:
    """The ``limit`` best candidates by ``score_key``, in the search's own order.

    Ranked as the pane lists them before anyone sorts the table - that score
    descending, a missing one last, ties in the search's order - so what a cap
    drops is the bottom of the pane's own default listing, and the top of it is
    the same as an uncapped search's. The candidates kept stay in the order the
    search gave them, as an uncapped result's do: the pane sorts the table
    itself, and among candidates a column cannot tell apart its sort is stable.

    :param candidates: The matched candidates, in the search's order.
    :type candidates: list[dict]
    :param score_key: The score the pane lists them by.
    :type score_key: str
    :param limit: How many to keep.
    :type limit: int
    :return: At most ``limit`` candidates.
    :rtype: list[dict]
    """
    if len(candidates) <= limit:
        return candidates
    ranked = sorted(
        range(len(candidates)),
        key=lambda index: _best_first(candidates[index].get(score_key)),
    )
    kept = set(ranked[:limit])
    return [candidate for index, candidate in enumerate(candidates) if index in kept]


async def _search_finished(
    message: str,
    mz: float,
    sample_item_id: str,
    data: list[dict],
    total: int,
    user_id: int | None,
    process_id: str | None,
) -> dict:
    """What a finished match search returns, with its result saved for the pane.

    The rows travel to the pane over HTTP, never in the completion notification:
    a Socket.IO emit is published to every backend process through Redis pub/sub,
    and a result the size of a large search's overran Redis' pub/sub buffer and
    disconnected every subscriber (see `match_results`). The notification says
    which search finished and how many rows it has; the pane fetches them by the
    notification's process id. A search no user ran has nobody to fetch it, and
    nothing is saved.

    :param message: What the notification says.
    :param mz: The m/z searched.
    :param sample_item_id: The sample searched.
    :param data: The candidates, as the pane reads them.
    :param total: How many compositions the search found, before any were
        dropped for matching another peak or past the cap.
    :param user_id: The account that ran the search.
    :param process_id: The search task's process id.
    :return: The controller's result: the counts, the rows, and notification
        data that carries no rows.
    :rtype: dict
    """
    summary = {
        "mz": mz,
        "sample_item_id": sample_item_id,
        "results": len(data),
        "total": total,
    }
    if user_id is not None and process_id is not None:
        await save_match_result(user_id, process_id, {**summary, "data": data})
    return {
        "message": message,
        "results": len(data),
        "total": total,
        "data": data,
        "_notification_data": summary,
    }


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def match_compositions_by_mz(
    sample_item_id: str,
    mz: float,
    mz_precision: float = cheminfo_config.DEFAULT_MZ_PRECISION,
    formula_ranges: str | None = cheminfo_config.DEFAULT_FORMULA_RANGE,
    ionization_mechanism_ids: list[str] | None = None,
    match_params: BaseMatchParams | None = None,
    isotopologues: bool = False,
    independent_transaction: bool = False,
    user_id: None | int = None,
    process_id: None | str = None,
    parent_id: None | str = None,
) -> dict:
    """
    Find molecular compositions for a given m/z value and compute potential
    match data for a specified sample.

    Steps:
    - Find compositions matching the m/z value using Mascope Tools
    - Match these compounds against a specified sample
    - Combine and format the results
    - Keep the best ``MATCH_RESULT_MAX_CANDIDATES``, cut down to the fields the
      search pane reads, and save them for the user who ran the search

    Match ion aggregation level is used to represent the match score of each formula result.
    Match isotopes are included in the result data for more detailed information.

    The completion notification carries the counts and no rows: the pane fetches
    the rows by the notification's process id from
    ``GET /api/cheminfo/mz/match/result/{process_id}`` (see `match_results` for
    why they no longer travel through Socket.IO).

    :param sample_item_id: Sample item ID to match against
    :type sample_item_id: str
    :param mz: The m/z value to search for
    :type mz: float
    :param mz_precision: The tolerance for m/z matching in ppm
    :type mz_precision: float
    :param formula_ranges: Formula ranges permitted in the results
    :type formula_ranges: None | str
    :param ionization_mechanism_ids: List of ionization mechanism IDs to query against
    :type ionization_mechanism_ids: None | list[str]
    :param match_params: Parameters for customizing the matching algorithm. Resolved
        from the sample's instrument when omitted, here rather than inside the
        aggregation call so the fit-score annotation sees the same parameters the
        match itself ran with.
    :type match_params: None | BaseMatchParams
    :param isotopologues: Whether the m/z may be any line of a candidate's ion,
        not only its monoisotopic one; see `retrieve_compositions_by_mz`. A
        result read at another line is kept only where the matched ion puts a
        line on the searched peak, as every result is.
    :type isotopologues: bool
    :param independent_transaction: Whether this is an independent transaction
    :type independent_transaction: bool
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking, and the key the result is saved
        under for the user
    :type process_id: None | str
    :param parent_id: Parent process ID for nested operations
    :type parent_id: None | str
    :return: Metadata (``results`` returned, ``total`` the compositions the
        search found) and the matched candidates as ``data``, each the matched
        ion with its composition result as ``cheminfo`` and its isotope lines
        as ``children``, cut down to what the pane reads (`_for_the_pane`)
    :rtype: dict
    """
    if match_params is None:
        match_params = await default_match_params(sample_item_id)

    # Get composition data
    runtime.logger.info(f"Starting composition search for m/z {mz}")
    cheminfo_result = await retrieve_compositions_by_mz(
        mz=mz,
        ionization_mechanism_ids=ionization_mechanism_ids,
        mz_precision=mz_precision,
        formula_ranges=formula_ranges,
        isotopologues=isotopologues,
    )

    cheminfo_data = cheminfo_result.get("data", [])
    cheminfo_results = cheminfo_result.get("results", 0)
    cheminfo_total = cheminfo_result.get("total", 0)

    # Return early if no composition data
    if not cheminfo_data:
        return await _search_finished(
            "No matching compositions found for the specified m/z and parameters.",
            mz=mz,
            sample_item_id=sample_item_id,
            data=[],
            total=0,
            user_id=user_id,
            process_id=process_id,
        )

    # Get matches against the sample
    runtime.logger.info(
        f"Matching {cheminfo_results} compounds against sample {sample_item_id}"
    )

    # Compute matches for the composition results
    # Matches are computed for all ionization mechanisms for each returned formula
    # and later filtered to keep only the one matching the original composition result.
    # Each formula once: a formula read under two mechanisms, or at two lines, is
    # still one compound, and every compound is matched under every mechanism.
    matches_result = await aggregate_sample_match_compounds(
        sample_item_id=sample_item_id,
        target_compound_formulas=list(
            dict.fromkeys(info["target_compound_formula"] for info in cheminfo_data)
        ),
        ion_mechanism_ids=ionization_mechanism_ids,
        match_params=match_params,
    )

    matches = matches_result.get("data", [])

    # Combine results data with cheminfo data
    data = []
    for info in cheminfo_data:
        # Find match data for the current composition finder result
        match_index = next(
            (
                index
                for index, match_compound in enumerate(matches)
                if info["target_compound_formula"]
                == match_compound["target_compound_formula"]
            ),
            None,
        )
        if match_index is None:
            # INFO per result row: fires inside the composition loop
            runtime.logger.info(
                (
                    "Match data not found for composition result: ",
                    f"{info['target_compound_formula']}",
                )
            )
            runtime.logger.debug(f"Composition result: {info}")
            # Skip this composition result if no match found
            continue
        match_compound = matches[match_index]

        # Iterate over match ions to find the one that matches the ionization mechanism
        # of the current composition result
        for match_ion in match_compound.get("children", []):
            match_ion.update(
                {"target_compound_formula": info["target_compound_formula"]}
            )
            # Find isotopes matching the ionization mechanism
            info_ionization_mechanism = info.get("ionization_mechanism", {})
            if (
                match_ion["ionization_mechanism_id"]
                == info_ionization_mechanism["ionization_mechanism_id"]
            ):
                match_isotopes = match_ion.get("children", [])
                # Make sure the matched peak is the one in the original composition result
                # This is important because when computing matches, the closest peak
                # to target m/z is selected, which may not be the same as the one used in
                # the composition search.
                match_mzs = [iso["sample_peak_mz"] for iso in match_isotopes]
                if info["sample_peak_mz"] not in match_mzs:
                    runtime.logger.debug(
                        f"Requested peak m/z ({info['sample_peak_mz']}) is not in matched m/zs: {match_mzs}. "
                        + f"Skipping the result ({info['target_compound_formula']})",
                    )
                    # Skip this result as the match is for a wrong peak
                    continue

                # Create combined result entry
                matched_info = {
                    **match_ion,
                    "cheminfo": info,
                    "children": match_isotopes,
                }
                data.append(matched_info)
                break

    # Harmonize scoring with the peak-centric engine: fit (v2) + plausibility +
    # tier per candidate, so the search speaks the same language as assignments.
    # Only when the feature is on - otherwise this long-standing search keeps
    # reporting the legacy match score and category it always has, and the extra
    # fields stay absent so the UI falls back to the legacy columns.
    scored = peak_assignment_enabled()
    if scored:
        _annotate_assignment_scores(data, match_params)

    # The pane lists the candidates by the score it shows, so the cap keeps the
    # head of that listing.
    matched = len(data)
    data = [
        _for_the_pane(candidate)
        for candidate in _best_candidates(
            data,
            score_key="fit_score" if scored else "match_score",
            limit=cheminfo_config.MATCH_RESULT_MAX_CANDIDATES,
        )
    ]

    message = f"Matched {matched} potential compounds with m/z {mz:.4f}."
    if len(data) < matched:
        message += f" Listing the best {len(data)}."
    runtime.logger.info(message)
    return await _search_finished(
        message,
        mz=mz,
        sample_item_id=sample_item_id,
        data=data,
        total=cheminfo_total,
        user_id=user_id,
        process_id=process_id,
    )
