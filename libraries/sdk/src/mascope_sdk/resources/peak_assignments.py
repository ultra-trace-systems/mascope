"""Peak assignments resource for the Mascope SDK.

Reads persisted peak-centric assignment results: every observed peak of a
sample with its committed formula, adduct, evidence, and confidence tier, as
produced by a server-side assignment run. Launches such a run on a sample,
records a verdict on one of its assignments, and scores an arbitrary
composition against a sample (see ``docs/dev/sdk_peak_assignment.md``).
Reads the verification verdicts of one sample, or of a whole batch or
dataset in one request.

Publishes a run an engine outside Mascope computed, with
:meth:`PeakAssignmentsResource.import_run`.

The two writes, :meth:`PeakAssignmentsResource.assign` and
:meth:`PeakAssignmentsResource.verify`, are sent once and never again on a
lost answer: a verdict sent twice is two labels in the confidence
calibration, and a launch sent twice is refused as already in flight. So are
the first and the last request of an import.
"""

import time
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, TypedDict

import pandas as pd
from loguru import logger

from .._http import http_get
from ..exceptions import (
    AssignmentInFlightError,
    AssignmentRunError,
    AssignmentTimeoutError,
    ConflictError,
    ImportValidationError,
    MascopeAPIError,
    MascopeConnectionError,
    MascopeError,
    SampleIneligibleError,
    ServerError,
    ValidationError,
)
from . import _assignment_import as _import
from ._base import (
    BaseResource,
    Needs,
    _coerce_datetime_columns,
    _coerce_utc_columns,
)


#: Rows requested per page when reading a run. The list endpoint caps a page
#: at 5000 rows (its own default is 1000); the SDK asks for the cap to
#: minimise round trips and pages until it has ``total`` rows.
PAGE_LIMIT = 5000

#: The run statuses nothing moves on from. ``completed`` has a ledger;
#: ``failed`` and ``cancelled`` have none.
TERMINAL_STATUSES = ("completed", "failed", "cancelled")

#: The code the server gives a 422 for a sample it will not assign, which
#: tells it apart from a request body it could not read (also 422).
SAMPLE_INELIGIBLE_CODE = "sample_ineligible"

#: The code the server gives a 409 that refused a request only because another
#: request on the sample was still running: nothing was applied, and the same
#: request goes through once that one finishes.
CLAIM_HELD_CODE = "assignment_claim_held"

#: How a server from before :data:`CLAIM_HELD_CODE` ends that 409's message,
#: and no other.
_CLAIM_HELD_PROSE = "Retry when it has finished."

#: Times a request the claim refuses is sent in all, and the seconds between
#: two sends: doubling from the first, up to the last. About five minutes in
#: all, which outlasts the slowest chunk a server applies.
CLAIM_ATTEMPTS = 20
CLAIM_PAUSES = (2.0, 15.0)

#: The role the two writes need, and the switch they need on the server.
_EDITOR = "editor on the sample, on a server with peak assignment enabled"

#: What an MS/MS or orthogonal confirmation may say it showed, and the
#: details whose claim names a class (3b) rather than a structure. The server
#: holds the whole mapping; these are what :meth:`PeakAssignmentsResource.verify`
#: checks before it sends anything.
_EVIDENCE_DETAILS = {
    "msms": ("library", "fragments", "loss"),
    "orthogonal": ("separation", "data_and_list", "class", "context_list", "homologue"),
}
_CLASS_DETAILS = ("loss", "class")

#: Default seconds between two looks at a launched run.
DEFAULT_POLL_INTERVAL = 5.0

#: Default seconds to wait for a launched run before handing back its id.
DEFAULT_WAIT_TIMEOUT = 1800.0

#: An import whose frame holds fewer rows than this share of the sample's
#: latest completed run is warned about: the batch ledger takes the sample's
#: whole contribution from the newest run, so the peaks left out leave it.
COVERAGE_WARNING_SHARE = 0.9


class AssignmentConfig(TypedDict, total=False):
    """The settings of one run, as the server's ``PeakAssignmentConfig``.

    Every key is optional: one left out takes the server's default, which
    for ``mz_precision_ppm``, ``formula_ranges`` and ``max_untargeted_peaks``
    means what the resolved ``profile`` gives. The server checks the values
    and answers a bad one with a 422; a key it does not know, it ignores.
    """

    #: Search the peaks the curated library left unassigned (Stage B).
    run_untargeted: bool
    #: Reagent chemistry preset: ``auto`` (read off the sample's mechanisms),
    #: ``none``, or a preset name.
    profile: str
    #: Sampled-matrix preset: ``auto`` (the profile's), ``none``, or a name.
    context: str
    #: m/z tolerance of the untargeted search, in ppm.
    mz_precision_ppm: float
    #: Element ranges of the untargeted search, e.g. ``"C0-80 H0-160 O0-50"``.
    formula_ranges: str
    #: How many of the most intense unassigned peaks the search takes.
    max_untargeted_peaks: int
    #: The least intensity a peak needs to enter the untargeted search.
    peak_intensity_threshold: float
    #: How many runner-up candidates are kept per peak.
    max_alternatives: int
    #: Measure the untargeted winners' formula-only shortlists and record each
    #: winner's ``confidence`` and ``is_tie`` in its provenance. A measured
    #: formula the evidence cannot separate from its winner counts in the
    #: winner's ``candidate_density``, which can cap it. Off by default.
    stage_b_confidence: bool
    #: How many untargeted winners, the most intense first, that measures.
    stage_b_confidence_peaks: int
    #: Evidence at or above which a row is tiered ``assigned``. The server
    #: also reads the old name ``identified_threshold``.
    assigned_threshold: float
    #: Evidence at or above which a row is tiered ``candidate``.
    candidate_threshold: float


def _is_lost(error: Exception) -> bool:
    """Whether a write's answer was lost, rather than the write refused."""
    if isinstance(error, MascopeConnectionError):
        return True
    return isinstance(error, ServerError) and error.status_code in (502, 503, 504)


def _latest_completed(runs: pd.DataFrame | None) -> pd.Series | None:
    """The newest completed run of a :meth:`~PeakAssignmentsResource.list_runs`
    frame, which is the one a ledger read without a run id reads."""
    if runs is None:
        return None
    completed = runs[runs["status"] == "completed"]
    if completed.empty:
        return None
    return completed.sort_values(
        "peak_assignment_run_utc_created", ascending=False
    ).iloc[0]


def _is_claim_held(error: ConflictError) -> bool:
    """Whether a 409 refused a request only because another one was running.

    By the code; a server from before the code says it in its message alone.
    """
    if error.code is not None:
        return error.code == CLAIM_HELD_CODE
    return error.message.endswith(_CLAIM_HELD_PROSE)


def _is_launch_claim_held(error: ConflictError) -> bool:
    """Whether a launch's 409 met the sample's claim held with no run in flight.

    The launch keeps its code ``assignment_in_flight`` and says so in
    ``claim_held``. A server from before that field sends none, and its 409
    is raised as it always was.
    """
    return error.detail.get("claim_held") is True


def _extended(error: Exception, extra: str) -> Exception:
    """The same kind of error as *error*, *extra* added to its message."""
    if isinstance(error, MascopeConnectionError):
        return type(error)(f"{error.message} {extra}", url=error.url)
    return type(error)(
        f"{error.message} {extra}",
        status_code=error.status_code,
        url=error.url,
        body=error.body,
    )


def _answer_lost(error: Exception, what: str) -> Exception:
    """The error of a write whose answer did not arrive, saying so.

    The server may have carried the write out: the request can reach it and
    the answer be lost on the way back, or a proxy give up on a request the
    server goes on to finish. Such a write is not sent again, so the caller
    is told what to look at before sending it themselves.

    :param error: What the HTTP layer raised.
    :param what: Where the write would show if it was carried out.
    :return: The same kind of error, its message extended; *error* itself
        when it is not a lost answer.
    """
    if not _is_lost(error):
        return error
    return _extended(
        error, f"The server may have carried it out: {what} before sending it again."
    )


class PeakAssignmentsResource(BaseResource):
    """Resource for reading peak-centric assignment results.

    A peak assignment run assigns a composition to *every* observed peak of a
    sample - database-known targets first (Stage A), then untargeted search
    (Stage B) - arbitrates a single owner per peak, and files each assignment
    into a confidence tier. A run is launched from the Mascope app, on
    ingest, or with :meth:`assign`; this resource reads the persisted
    results, and records a person's verdict on one of them with
    :meth:`verify`.

    A person can also overrule the engine on a single row from the app's peak
    inspector - promoting a close alternative, or committing a re-search hit.
    Such a row reads back with ``source`` ``manual`` (see :meth:`get`), which
    is why a run does not partition into ``database`` plus ``untargeted``.

    Example::

        from mascope_sdk import MascopeClient

        mascope = MascopeClient()

        # Run history of a sample, newest first
        runs = mascope.peak_assignments.list_runs("sample-123")

        # The full ledger of the latest completed run (one row per peak)
        assignments = mascope.peak_assignments.get("sample-123")
        assignments.attrs["run"]  # run metadata (engine_version, config, ...)

        # Only the confidently assigned peaks
        assigned = mascope.peak_assignments.get("sample-123", tier="assigned")

        # Run the engine on the sample and read what it assigned
        assignments = mascope.peak_assignments.assign("sample-123")
    """

    def _get_envelope(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """GET *path* and return the full response envelope.

        The shared ``_get`` unwraps responses to their ``data`` field, which
        drops the ``total`` the paged ledger read needs to know when it has
        the whole run - so the paging loop reads the envelope itself.
        """
        response = http_get(
            url=self._client.url,
            path=path,
            access_token=self._client.access_token,
            params=params,
            timeout=self._client._timeout,
            verify_ssl=self._client._verify_ssl,
            service_name=self._client._service_name,
        )
        return response.json()

    def list_runs(
        self, sample_id: str, include_decoys: bool = False
    ) -> pd.DataFrame | None:
        """List the peak assignment runs of a sample, newest first.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param include_decoys: List the sample's decoy runs too: the in-app
            engine re-run with the sample's chemistry made wrong on purpose
            (the m/z axis shifted, or the adducts swapped), whose ``decoy``
            names the arm. Left out by default, so the first completed run is
            always one that reads the sample as it is. A server older than the
            parameter lists no decoys either way.
        :type include_decoys: bool, optional
        :return: A DataFrame with one row per run, containing:

                 - ``peak_assignment_run_id``: Run identifier
                 - ``engine``: Which engine produced the run - ``mascope`` for
                   a run this deployment computed, otherwise the name of the
                   external engine that published it (see
                   :meth:`~mascope_sdk.MascopeClient.peak_assignments`). Never
                   null: rows predating the column were backfilled to
                   ``mascope``, and the name is reserved server-side so an
                   import cannot claim it. ``batch`` is the ledger derived
                   from the batch peaks for a sample that has no run of its
                   own - listed after the real runs, always ``completed``,
                   and what :meth:`get` falls back to for such a sample.
                 - ``engine_version``: Assignment engine version
                 - ``status``: ``pending`` -> ``running`` -> ``completed`` |
                   ``failed`` | ``cancelled``; ``importing`` while an external
                   run is still being uploaded (its rows are not servable yet)
                 - ``config``: Run configuration (dict)
                 - ``tier_bands``: The ``assigned`` / ``candidate`` evidence
                   thresholds this run tiered with (dict) - evidence being a
                   row's ``fit_score`` weighted by the chemical plausibility
                   of the formula it commits. A tier is only comparable across
                   engines under the bands that produced it. Null for runs
                   predating the column.
                 - ``calibration``: What an external engine disclosed about
                   its calibration at import (dict). Null for ``mascope``
                   runs, whose calibration state is the sample's own.
                 - ``sigma_ppm`` / ``sigma_source``: The mass-error width
                   the run scored at [ppm], and where it came from:
                   ``fitted`` or ``instrument_class`` for a ``mascope`` run,
                   the engine's own word for an imported one.
                 - ``mu_ppm`` / ``mu_source``: The mass-error centre the
                   run corrected by [ppm], and where it came from. All four
                   are null for a run that never reached scoring, an import
                   that disclosed no width, and the ``batch`` run.
                 - ``decoy``: The arm of a decoy run (``mz_shift_ppm=+9``,
                   ``mz_shift_da=+0.35``, ``swap_adducts``); null for every
                   other run, and absent from a server older than decoys.
                   Its ``config`` names the run it is a decoy of under
                   ``decoy_arm``.
                 - ``peaks_current``: Whether a completed run's rows still
                   name the sample's peaks. False once the peaks were found
                   again after the run (peak detection run again, a refit, a
                   restored filestore): its rows no longer match the peak
                   list, so re-run the assignment before reading it as the
                   sample's result. Null for a run that is not completed or
                   has no rows, for the ``batch`` run, when the server could
                   not read the peaks, and absent from an older server.
                 - ``error``: Failure reason, if any
                 - ``peak_assignment_run_utc_created`` /
                   ``peak_assignment_run_utc_completed``: Timestamps (UTC)

                 Returns None if the sample has no runs.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample is not found.
        :raises MascopeAPIError: If the API request fails.

        Example::

            runs = mascope.peak_assignments.list_runs("sample-123")
            completed = runs[runs["status"] == "completed"]
        """
        data = self._get(
            f"peak-assignments/sample/{sample_id}/runs",
            params={"include_decoys": "true"} if include_decoys else None,
        )
        if not data:
            return None
        return _coerce_utc_columns(_coerce_datetime_columns(pd.DataFrame(data)))

    def get(
        self,
        sample_id: str,
        *,
        run_id: str | None = None,
        tier: str | None = None,
        engine_tier: str | None = None,
        tier_disagrees: bool | None = None,
        role: str | None = None,
        source: str | None = None,
        level: str | None = None,
    ) -> pd.DataFrame | None:
        """Get the peaks-with-assignments ledger of a sample, one row per peak.

        Reads the requested run (or the latest completed run) in full: the
        endpoint is paginated, and this method pages internally until it has
        every matching row, so the caller never sees a page boundary. The run
        metadata (engine, engine version, status, config, tier bands,
        calibration disclosure, timestamps - the full run record listed under
        :meth:`list_runs`) is attached on ``df.attrs["run"]`` as a dict.

        Rows are the slim ledger projection: per-peak scalars plus the
        flattened provenance scalars (``evidence``, ``p_correct``,
        ``p_correct_provisional``, ``corroboration_adducts``,
        ``corroboration_channels``, ``candidate_density``, ``mass_z``,
        ``reference_listing``, ``manual_action``, the four rule records
        ``tier_reason_rules``, ``mass_gate_corroborated``,
        ``envelope_absent_lines`` and ``peak_unseparated``, and the
        identification level's ``level_evidence`` and ``level_lift`` beside
        its ``level``, and on a row without a formula why it has none:
        ``unexplained``, ``unexplained_rule``, ``unexplained_refused`` and
        ``refused_candidates``). The
        inspector-detail JSON (``alternatives``, ``provenance``) of a single
        assignment is served by :meth:`detail`.

        ``p_correct`` is empty while the confidence curve the run read it at
        is provisional (``p_correct_provisional`` true), as every curve that
        ships is today: read ``tier`` and ``evidence`` instead. The peak
        assignment guide's `Calibrated confidence
        <https://github.com/ultra-trace-systems/mascope/blob/master/docs/user/how-it-works/peak-assignment.md#calibrated-confidence-probability-of-being-correct>`_ says why.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param run_id: Specific run to read. Defaults to the latest completed
                       run, resolved via :meth:`list_runs`.
        :type run_id: str, optional
        :param tier: Filter by confidence tier: ``assigned`` | ``candidate``
                     | ``below_assignability`` | ``unassigned``. The server
                     still accepts the legacy spelling ``identified`` for
                     ``assigned``, so older scripts keep working.
        :type tier: str, optional
        :param engine_tier: Filter by the tier the producing engine itself
                            concluded. Only an imported run carries one, and
                            a sample read from the batch ledger on the M0 row
                            an import's verdict is about - an in-app row's
                            engine tier IS its ``tier`` - so this matches
                            nothing on an in-app run.
        :type engine_tier: str, optional
        :param tier_disagrees: With ``True``, keep only the rows where the
                               engine's own tier differs from this server's;
                               with ``False``, only those where they agree.
                               Rows carrying no engine tier are excluded either
                               way, since absence is not agreement. Done
                               server-side rather than over the returned frame
                               because the endpoint is paged: the disagreements
                               on a dense run are a handful of rows out of tens
                               of thousands.
        :type tier_disagrees: bool, optional
        :param role: Filter by peak role: ``M0`` | ``iso_child`` | ``reagent``
                     | ``artifact`` | ``unassigned``.
        :type role: str, optional
        :param source: Filter by assignment source: ``database`` (Stage A, the
                       curated target library) | ``untargeted`` (Stage B, the
                       composition search) | ``manual`` (a person assigned this
                       row by hand, in the app's peak inspector) | ``reagent``
                       (the reagent pre-pass claimed the peak as the ionization
                       source's own ion) | ``artifact`` (the artifact pre-pass
                       claimed it as an instrument side lobe). Peaks nothing
                       explained carry no source at all, so the five values
                       plus null cover the run. Note that ``manual`` is not a
                       subset of the two stages: a curated row *leaves*
                       ``database``/``untargeted``, so partitioning a run into
                       those two frames alone silently drops every hand-assigned
                       peak, and every reagent and artifact peak with it.
        :type source: str, optional
        :param level: Filter by identification level, on peaky's scale:
                      ``5b`` | ``5a`` | ``4c`` | ``4b`` | ``4a`` | ``3c`` |
                      ``2c`` | ... (``1``, ``2a``, ``2b``, ``3a`` to ``3d``),
                      or a bucket, ``reagent`` | ``NA``. Only the rows of an
                      in-app run made since the level carry one, so this
                      matches nothing on an imported or an older run.
        :type level: str, optional
        :return: A DataFrame with one row per observed peak, containing:

                 - ``peak_assignment_id``, ``peak_assignment_run_id``
                 - ``sample_item_id``, ``sample_peak_id``
                 - ``sample_peak_mz``, ``sample_peak_intensity``,
                   ``sample_peak_tof``
                 - ``role``, ``tier``, ``source``
                 - ``engine_tier``: the tier the engine that produced the row
                   reached on its own terms, when it stated one. Only an
                   imported run carries it - an in-app row's engine tier IS its
                   ``tier`` - so it is null on most frames. Where it differs
                   from ``tier`` the two engines disagree about how much
                   confidence the evidence supports, which is what makes an
                   imported run worth reading beside an in-app one. Unlike
                   ``tier`` it is checked against no bands and feeds no
                   cross-sample roll-up.
                 - ``assigned_formula``, ``ion_formula``,
                   ``ionization_mechanism_id``
                 - ``isotope_label``, ``isotope_formula``
                 - ``fit_score``, ``mz_error_ppm``, ``abundance_error``
                 - ``evidence``: ``fit_score`` weighted by the chemical
                   plausibility of ``assigned_formula``, and the quantity the
                   row's ``tier`` was read off under the run's ``tier_bands``.
                   ``fit_score`` is unchanged beside it as the pure fit
                   measurement.
                 - ``p_correct``: the probability the row is correct, read
                   off the run's confidence curve; empty while that curve is
                   provisional, as every curve that ships is today (see
                   "Calibrated confidence" in the peak assignment guide).
                 - ``p_correct_provisional``: true where the curve the run
                   read ``p_correct`` at is provisional, which is why that
                   ``p_correct`` is empty.
                 - ``corroboration_adducts``
                 - ``corroboration_channels``: how many of the run's ionization
                   channels committed this row's neutral, less those that do
                   not count for the row (rule ``shared_isotope_lines``).
                   Independent evidence
                   for the formula rather than for the peak, and unlike
                   ``corroboration_adducts`` it reaches untargeted rows too -
                   that one counts the adducts a CURATED compound matched
                   through. Not folded into ``p_correct``. The run's
                   ``config.cross_channel`` holds the channels it searched.
                 - ``candidate_density``: how many formulas the peak's own
                   evidence could not tell apart from the one this row commits,
                   1 meaning nothing ties it. Not recoverable from
                   ``alternatives``, which the run caps at ``max_alternatives``.
                   Null on an isotopologue and on an imported row - an external
                   engine's own count, where it publishes one, stays in
                   ``provenance.engine_provenance`` and is not read into this
                   column, because it is a different measurement.
                 - ``mass_z``: how far the row's mass error sits from the
                   centre of the run's measurement model, in its width: the
                   model the row's fit was scored at too. That is the model
                   Stage A fitted on the target library's lines (version 1),
                   or the one the run refitted over its own corroborated
                   assignments and the source's own lines (version 2) where
                   that moved the centre or the width. Where the run's
                   commits follow the mass range the centre does too, and is
                   read at the row's own m/z. The run's
                   ``config.measurement_model`` holds the model, its
                   ``version``, ``centre`` and any ``trend``, and under
                   ``gate`` what the mass gate capped (a run from before it
                   kept these in ``config.pattern_scoring`` and
                   ``config.mass_calibration``); a row beyond three widths
                   with nothing but the mass fit behind it is capped, and
                   says so in its detail provenance.
                 - ``reference_listing``: what a reference list calls the
                   formula, where the run matched it from one - a dict with
                   the first compound's ``name``, the list it comes from
                   (``source``) and its ``inchikey``, the ``tags`` the lists
                   carry (``background``) and the ``total`` of names
                   matched. A row matched to a target compound carries what
                   the compound declares under ``target``, a candidate as a
                   list's name is: ``label`` (``"target"``), ``name``,
                   ``inchikey`` and ``listed`` (whether an active list the
                   server matches against carries the key; None where the
                   compound declares none). A compound that declares
                   neither a name nor a key adds no ``target``. A
                   target row no list names has
                   null list fields and a ``total`` of 0. Null on a row
                   neither names. The full list is
                   ``provenance.reference_identities`` in :meth:`detail`,
                   whose ``reference_listing`` carries the same ``target``.
                 - ``manual_action``: the hand edit that wrote the row
                   (``provenance.manual.action`` in :meth:`detail`), such as
                   ``set_assignment`` or ``promote_alternative``; null on a
                   row no hand edit wrote.
                 - ``tier_reason_rules``: the ``rule`` of each of the row's
                   tier reasons, in order (``provenance.tier_reasons`` in
                   :meth:`detail` has their details); null where it records
                   none.
                 - ``mass_gate_corroborated``: whether the mass gate names a
                   corroboration for the row
                   (``provenance.mass_gate.corroborated_by``); null where the
                   row has no mass gate record.
                 - ``envelope_absent_lines``: how many lines of the row's
                   predicted envelope the spectrum should have shown and does
                   not hold (``provenance.predicted_envelope``); null where
                   the row has none.
                 - ``peak_unseparated``: whether the instrument did not
                   separate the row's peak from a neighbour
                   (``provenance.peak_separation``) and no other channel
                   commits its neutral on a separated peak
                   (``provenance.cross_channel.separated_through``); null
                   where the run did not read the peak's width. These four
                   let a reader of a whole run, such as the gate card, skip
                   one :meth:`detail` read per row.
                 - ``level``: the row's identification level on peaky's
                   scale (scale 0.13; Schymanski et al. 2014), derived by
                   its rules from the facts the run recorded - ``5b``
                   rejected by a check or untestable, ``5a`` a competitor
                   ion left in the calibrated window or a ceiling, ``4c``
                   the ion's formula only, ``4b`` the neutral formula by
                   exclusion, ``4a`` the split pinned with a positive fact,
                   ``3c`` one named compound, ``2c`` one structure by
                   enumeration - or a bucket, ``reagent`` (the reagent's
                   own molecules) or ``NA`` (not assessed on the instrument
                   class, as a TOF sample alone). An isotopologue carries
                   its monoisotopic row's level. It moves no tier. Null on
                   a row that commits no formula, an imported row, a row of
                   a sample with no calibrated window and a run made before
                   the level.
                 - ``level_evidence``: one line naming what earned the level.
                 - ``level_lift``: what would raise it, from the facts the
                   row lacks. The facts and the competitors behind all three,
                   each with the test that put it out or ``open``, are
                   ``provenance.identification_level`` in :meth:`detail`.
                 - ``ion_only_why``: on a ``4c``, why the row reads the ion
                   formula only, ``<kind>: <detail>`` (``ion-only channel``,
                   ``acid cluster``, ``record-made row``, ``split open``);
                   null elsewhere.
                 - ``fact_kind``, ``fact_family``: on a ``4a``, ``3c`` or
                   ``2c``, the kinds of its positive facts, each family
                   before its kinds (``ion: 13C, 34S | split: 15N label``),
                   and the families (``ion``, ``split``, ``ion|split``);
                   null elsewhere.
                 - ``engine_level``: the identification level the engine
                   that produced the row stated, in the same scale, as an
                   import sent it beside its ``engine_tier``. Null on an
                   in-app row, whose level is ``level``, and wherever the
                   engine stated none. It moves no tier.
                 - ``batch_level``: on a row derived from the batch ledger
                   (a sample with no run of its own), the batch's
                   identification level, a dict of ``level``, ``evidence``,
                   ``lift``, ``batch_peak_id``, ``batch_level`` (the batch
                   peak's own) and ``about``: ``member`` for the level the
                   batch stated of this sample's peak, else ``batch_peak``
                   for the batch peak's own, on the row that is its
                   consensus reading. The row's own ``level`` is only ever
                   a run's. Null on a run's rows, whose
                   batch overlay is in :meth:`detail`.
                 - ``unexplained``: why a row without a formula has none,
                   one reason from a closed list: ``search_off`` (the run
                   searched no formula), ``below_height_limit`` (under its
                   peak intensity threshold), ``past_peak_limit`` (left out
                   by its limit on untargeted peaks), ``no_formula_in_window``
                   (searched, no formula of the opened elements within the
                   mass window), ``every_candidate_refused`` (searched, a
                   test refused every formula found), ``reading_taken_away``
                   (a later step of the run took its reading) or
                   ``cleared_by_hand`` (a person's edit of another row). Null
                   on a row with a formula or a role, and on a run made
                   before the record: it does not say why, and is not
                   guessed.
                 - ``unexplained_rule``: on ``reading_taken_away``, the step
                   that took it: ``election``, ``envelope_claim`` or
                   ``judging``.
                 - ``unexplained_refused``: on ``every_candidate_refused``,
                   how many formulas the search refused.
                 - ``refused_candidates``: on a bright peak (S/N 5 or more)
                   whose every candidate was refused, the closest of them, a
                   list of dicts of ``formula``, ``ion``, ``mechanism``,
                   ``mz_error_ppm``, ``score`` and the test that refused it
                   (``refused_by``). Refused readings, never a suggestion:
                   they are not the row's formula and count nowhere. The
                   elements and the window searched are the run's
                   ``config.resolved_profile``.
                 - ``target_compound_id``, ``target_ion_id`` (set for
                   database-sourced assignments)
                 - ``owner_peak_assignment_id`` (for isotope children, the
                   M0 assignment that owns them)

                 Rows are ordered by m/z. The run metadata dict is on
                 ``df.attrs["run"]``. Returns None if the sample has no
                 completed run (and ``run_id`` was not given), or if no rows
                 match the filters.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample (or the given run) is not found.
        :raises ValidationError: If a filter value is not one of the accepted
                                 enum values (server-side 422).
        :raises MascopeAPIError: If the API request fails.

        Example::

            assignments = mascope.peak_assignments.get("sample-123")
            print(assignments.attrs["run"]["engine_version"])
            assignments["tier"].value_counts()

            # Untargeted winners only
            stage_b = mascope.peak_assignments.get(
                "sample-123", source="untargeted"
            )

            # Hand-curated rows only
            curated = mascope.peak_assignments.get(
                "sample-123", source="manual"
            )

            # Where an imported run's engine and this server disagree
            disputed = mascope.peak_assignments.get(
                "sample-123", tier_disagrees=True
            )
            disputed[["sample_peak_mz", "assigned_formula", "tier", "engine_tier"]]
        """
        # Resolve the run client-side (the ledger response carries no run
        # object), so the call is deterministic and the run metadata can be
        # attached to the result. A run named by its id may be a decoy, which
        # the default listing leaves out.
        runs = self.list_runs(sample_id, include_decoys=run_id is not None)
        run_meta: dict[str, Any] | None = None
        if run_id is None:
            if runs is None:
                logger.info("Sample '{}' has no peak assignment runs", sample_id)
                return None
            completed = runs[runs["status"] == "completed"]
            if completed.empty:
                logger.info(
                    "Sample '{}' has no completed peak assignment run", sample_id
                )
                return None
            latest = completed.sort_values(
                "peak_assignment_run_utc_created", ascending=False
            ).iloc[0]
            run_id = latest["peak_assignment_run_id"]
            run_meta = latest.to_dict()
        elif runs is not None:
            match = runs[runs["peak_assignment_run_id"] == run_id]
            if not match.empty:
                run_meta = match.iloc[0].to_dict()

        params: dict[str, Any] = {
            "peak_assignment_run_id": run_id,
            "limit": PAGE_LIMIT,
            "offset": 0,
        }
        # `tier_disagrees` is included on `False` too - it is a tri-state, and
        # False is a real query (rows whose engine agreed), not "unset".
        for key, value in (
            ("tier", tier),
            ("engine_tier", engine_tier),
            ("tier_disagrees", tier_disagrees),
            ("role", role),
            ("source", source),
            ("level", level),
        ):
            if value is not None:
                # Lower-cased rather than left to `str(True)`: the server parses
                # the query string, and "true" is the spelling every HTTP client
                # and every reader of a request log expects.
                params[key] = str(value).lower() if isinstance(value, bool) else value

        # Page until we have `total` rows. Ordering is stable server-side
        # (m/z with the primary key as tiebreak), so paging never drops or
        # repeats a row.
        rows: list[dict[str, Any]] = []
        while True:
            envelope = self._get_envelope(
                f"peak-assignments/sample/{sample_id}", params=dict(params)
            )
            page = envelope.get("data") or []
            total = envelope.get("total", len(page))
            rows.extend(page)
            if not page or len(rows) >= total:
                break
            params["offset"] = len(rows)

        if not rows:
            logger.info(
                "Run '{}' of sample '{}' has no assignments matching the filters",
                run_id,
                sample_id,
            )
            return None

        df = _coerce_utc_columns(_coerce_datetime_columns(pd.DataFrame(rows)))
        df.attrs["run"] = run_meta or {"peak_assignment_run_id": run_id}
        return df

    def detail(self, sample_id: str, peak_assignment_id: str) -> dict | None:
        """Get one assignment in full, including ``alternatives`` and
        ``provenance``.

        The complement of :meth:`get`, whose rows are a slim projection: this
        fetches the inspector-detail JSON of a single assignment - the ranked
        alternative compositions considered for the peak and the full scoring
        provenance. Every ``p_correct`` in them, the earlier readings a hand
        edit or a batch claim keeps on the row included, is empty while the
        curve it was read at is provisional, and so is each corroboration
        ``boost`` beside it; ``engine_provenance`` is served as imported.

        Every committed row's provenance carries ``tier_reasons``: why it holds
        the tier it holds, as a list of ``{rule, detail, caps}``. ``caps`` marks
        a reason that would take the top tier - a radical neutral, a nitrate
        cluster around a neutral with no oxygen (rule ``oxygen_free_cluster``),
        a peak whose evidence left rivals standing with nothing else
        corroborating it, a formula the search found on one peak, or one only
        the target library names, that nothing else in the run saw (rule
        ``lone_peak``), a match a reference list names, none of whose isotope
        lines was read, with no second channel or series of its batch
        corroborating it (rule ``no_line_read``), a formula the run's chemistry
        context holds only on corroboration - sulfur, or two or more nitrogens
        with fewer than two oxygens per nitrogen, with no second channel, series
        or line of that element's own heavy isotope seeing it (rule
        ``context_prior``), a formula only the carbon skeleton of its
        organonitrate groups brings inside the context's windows, on a nitrate
        run that reads that skeleton (rule ``nox_skeleton``), a line of its own isotope
        pattern the spectrum should show and does not (rule ``absent_line``),
        a peak the instrument did not separate from a neighbouring one (rule
        ``unresolved_peak``, with the neighbour's ``neighbour_peak_id`` and
        ``neighbour_mz``, its distance in widths at half maximum
        (``widths``), its ``height_ratio`` against the peak's and the
        ``critical_widths`` the pair would need), a formula shaped like a mass
        fit, a peak a committed neighbour's envelope already predicts, an
        isotopologue whose mass error does not follow its monoisotopic row's, or
        a demote an earlier pass made. A row with no such reason lists what it
        kept its tier ON instead, what saw it a second time first: a second
        channel (``corroborated``), a line of its own isotope pattern
        (``second_line``) or the reference list that names it (``on_a_list``).
        A search row the run read as a chlorine or bromine formula from its
        twin line carries ``provenance.halogen_twin``: the ``halogen``, the
        twin's ``twin_mz``, its ``ratio`` to the row's peak beside one atom's
        (``one_atom_ratio``), and the halogen-free reading it ``replaced``
        (null where the search had left the peak unexplained), which also
        leads its alternatives.
        A row whose evidence is under the top band names that band first (rule
        ``evidence_band``, with the ``band`` its evidence reaches). It is where
        the row stands before any rule, not a rule, so it never ``caps``.
        Rule ``in_source_fragment`` neither caps nor keeps a tier: the row's
        ion is a heavier committed ion of its channel less a small neutral the
        source can shed, on a shorter peak, so the peak may be that ion's
        fragment. Its
        ``cross_channel`` block then lists them under ``in_source_fragment_of``
        (``parent``, ``loss``, ``via``, ``parent_peak_assignment_id``,
        ``height_ratio``, the brightest first), and the heavier row its
        fragments under ``in_source_fragments``. The brightest row of a
        neutral's channel at candidate or better carries
        ``intensity_consistency`` there too, one entry per other channel of
        its neutral whose pair with the row's own five or more of the
        sample's other neutrals share; a pair of two other channels is on
        their rows, not this one. Each holds ``log_ratio`` (the natural log of the
        second channel's peak over the first's), the sample's ``centre`` and
        ``spread`` for that pair over ``n_reference`` other neutrals, ``z``
        and ``band`` (``consistent``, ``loose``, ``outlying``). Neither
        reading is weighed.
        Rule ``shared_isotope_lines`` neither caps nor keeps a tier: a
        channel commits the row's neutral and does not count as a second
        channel, because the row's peak and the other channel's are both
        isotope lines of one other neutral. ``provenance.uncounted_partners``
        lists each partner row not counted: its channel (``via``),
        ``partner_peak_assignment_id`` and ``partner_mz``, the other neutral
        (``owner``), and the line on each peak (``line`` and
        ``partner_line``, each with its ``label`` and the owner's row as
        ``owner_peak_assignment_id`` and ``owner_mz``); ``claimed`` is true
        where the run then read that partner's peak as that line.
        Rule ``unread_line`` neither caps nor keeps a tier: none of the lines
        the run asked is absent, and some could not be read (state
        ``untestable`` in ``predicted_envelope``, below); ``lines`` names
        them; the identification level, on peaky's rules, caps nothing on
        a line it cannot read. Rules only ever demote, and the run's ``config.tiering`` records the
        rule set's version and the thresholds it judged at - a tier is only
        comparable across two runs together with those. Beside it,
        ``config.identification_level`` records the level rules' version
        (``level_rules_version``, 9 and up on peaky's scale, ``scale``),
        the level options, how many rows the run stated at each level and
        bucket, and, where its rows lack a fact the rules read,
        ``needs_rerun`` with ``missing_facts``; an older run keeps that
        inside ``config.tiering``. A peak read as an
        assigned neighbour's isotopologue (rule ``envelope_claim``) carries
        ``provenance.envelope_claim``: the line, its predicted and observed
        height, how its mass error follows the neighbour's, and the reading it
        displaced, which is also its first alternative. The displaced reading's
        ``tier`` is the one its evidence gave it, before any rule of the run
        held it lower. A monoisotopic row of a run that read the sample's
        peaks carries ``provenance.predicted_envelope``: the signal-to-noise
        its lines were asked at (``snr``, ``detect_snr``, ``asks_share``),
        how many lines it left unasked because their predicted height is under
        the smallest peak the list keeps near them (``under_list_floor``), and
        each line asked, with its ``line`` (the isotopologue's label, such as
        ``81Br``), ``predicted_mz``, ``predicted_share``, ``expected_snr``,
        ``tof_m2`` where a TOF asked it as a bromine or chlorine ion's own M+2
        line whatever its share, ``bromine_m2`` where another instrument asked
        it as a bromine ion's own 81Br line whatever its expected
        signal-to-noise, and ``state`` (``found``, with the
        ``peak_id``, ``mz_error_ppm``, ``observed_share`` and
        ``abundance_error`` (the share's error relative to the predicted one)
        of the peak read as it, and ``nearest_peak_id`` where the run's match
        takes another peak, the nearest one in its window; ``absent``;
        or ``untestable``, with ``untestable`` saying why: ``artifact`` where
        only artifact rows' peaks sit in its window, ``out_of_range`` where it
        lies outside the m/z range the sample measured, or, for a sample that
        records none, beyond its first or last listed peak; or ``neighbour``
        where a peak taller than the line can be sits within one peak width,
        with that peak's ``peak_id``, its distance in peak ``widths`` and its
        ``height_ratio`` to the line's predicted height; or ``owner_line``
        where every peak that reads as the line is an isotope line of another
        neutral the run committed, with that peak's ``peak_id``, the other
        neutral (``owner``), its line (``owner_line``) and its row
        (``owner_peak_assignment_id``, ``owner_mz``). A found line that was
        read past such peaks lists them under ``passed_over``). Beside the
        lines asked it lists every other line of the pattern from 0.1 % of
        the row's own line up under ``not_asked``, each with its ``line``,
        ``predicted_mz``, ``predicted_share`` and, where the peak has a
        signal-to-noise, ``expected_snr``, no ``state`` as no peak is read
        for it, and ``under_list_floor`` where the list's floor rather than
        the signal-to-noise left it; counts the lines not asked under 0.1 %
        in ``not_asked_left_out``; and holds ``pattern_share_total``, the sum
        of every line's share, the row's own 1 and the lines left out
        included. The pattern is the one predicted to the run's envelope
        floor; a run from before these keys carries none of them. Where the run
        read the file's line widths such a row also carries
        ``provenance.peak_separation``: the width at
        its peak's m/z (``fwhm_ppm``), whether the instrument ``separated`` the
        peak from every other peak at least 0.3 of its height, how many it did
        not (``unseparated``), and the nearest of those as ``neighbour``
        (``peak_id``, ``mz``, ``widths``, ``height_ratio``,
        ``critical_widths``). Its ``cross_channel`` block then lists, under
        ``separated_through``, the run's other channels that commit the
        neutral on a peak the instrument separated, the one escape from
        ``unresolved_peak``. Such a row carries what the run measured of its
        peak, with no rule or cap, as ``provenance.peak_facts``, which the
        identification level reads and the tier reasons cite:
        ``absent_line`` and ``unread_line`` (as the reasons of those names
        less ``rule`` and ``caps``), ``unresolved_peak`` where no partner on
        a separated peak lifts it, ``separated_through``, and
        ``formula_structures``: how many structures its neutral formula
        permits by enumeration under the rules of peaky's level 2c
        (``count``, None where the formula was not enumerated, ``peroxide``,
        ``rules`` and the sentence ``detail``); beside them the facts the
        level stage records and the level reads: ``competitors``,
        ``isotope_lines``, ``split``, ``amine``, ``fluorine``, ``cf2_ladder``
        and ``name_universe``. The level's record,
        ``provenance.identification_level``, holds the level, its
        ``claim``, ``evidence`` and ``lift``, ``ion_only_why``,
        ``fact_kind``, ``fact_family``, the ``competitors_left``, the
        reasons of a 5b (``rejected_by``, ``untested``) and the
        ``ceilings`` of a 5a, the ``split``, ``rule_3c_why`` and its
        ``rivals``: the competitors in the window, each with the test that
        put it out or ``open``. A committed monoisotopic row carries
        ``provenance.rival_set``: the other ions the run measured on its peak,
        each with its fit, mass error, whether its own line sits there, the
        frame it was measured in (``known_set`` or ``search``) and whether the
        evidence could not separate it from the row, and the row's own fit, at
        the model the run's caps read (``model_version``). Its members
        include every formula the search scored for the peak, whatever its
        ranking made of it, each only where the gate kept its line there. The
        ten with the best evidence are named; ``rivals_unlisted`` counts the
        others it measured, and ``rivals_unlisted_tied`` those of them whose
        fit ties the row's. The row's ``confidence``, ``is_tie`` and ``candidate_density`` are read
        off the whole set.
        A row whose stored ``alternatives`` the run's cap cut carries
        ``provenance.rivals_past_cap``: how many rival formulas the cap left
        out. A formula the search found carries beside it
        ``formula_only_past_cap``, how many of those are the search's
        shortlist names, which carry no measurement of their own, and
        ``contenders_past_cap``, the formulas of the others: other readings'
        lines on the peak. Its ``rival_set`` counts under
        ``contenders_not_held`` the ones of those no frame measured there.
        A list hit of a run that searched carries ``provenance.grid_rivals``:
        the closed-shell formulas the search could not separate from it on its
        own scale, the first few by name, its fit on that scale, how many
        rivals only plausibility held back (``fit_tied``), how many of the
        window's ions its candidate limit left unscored (``unscored``), and
        whether the searched element box holds its formula. Where a rival cleared the
        list's prior and the list hit kept its peak all the same, the block
        names that rival under ``held_against``, with ``why``:
        ``unexplained_lines`` (the rival leaves the hit's own tracking isotope
        lines, listed by m/z, unexplained) or ``target_library``. A search row
        that took a list hit's peak carries ``provenance.list_reading``: the
        list's formula, ion, source, compound and tier, the evidence of both
        readings, and the prior they were weighed with. As on a claim's
        displaced reading, that ``tier`` is the one the list reading's evidence
        gave it, before any rule of the run held it lower. The list's reading is
        also the row's first alternative, marked ``displaced_by_rival``.

        Where the row commits a molecule, each alternative that is a radical
        carries ``radical_beside_molecule`` True: a radical is no rival to a
        molecule, and a run's rivals leave it out. The server marks it as the
        row is read. The key is absent on every other alternative, on a row
        derived from the batch ledger, and from a server that predates it.

        On a hand-curated row (``source`` ``manual``) the provenance also
        carries a ``manual`` block recording who changed what: ``action``,
        ``user_id``, ``at``, and ``previous`` - the displaced winner, kept
        verbatim so an override can be audited and undone. When the override
        stripped the isotopologues of the main peak the row was, they are
        archived under ``manual.demoted`` (one entry per isotopologue) so
        committing that compound back as the main peak, under the same adduct,
        restores them. Those stripped isotopologues are themselves ``source``
        ``manual`` rows, but ``unassigned`` and carrying no formula - a manual
        row is not necessarily an assigned one.
        Undoing an override restores the row, without its ``manual`` block.
        ``undone["edits"]`` then lists the edits undone, each with
        ``user_id``, ``at``, ``undone_by`` and ``undone_at``.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param peak_assignment_id: The ID of the assignment
                                   (``peak_assignment_id`` column of
                                   :meth:`get`).
        :type peak_assignment_id: str
        :return: The full assignment record: every :meth:`get` column plus
                 ``alternatives`` (list) and ``provenance`` (dict), and
                 ``batch_co_variation``: what the batch's *Read co-variation*
                 run says of the batch peak the row's peak is in, where the
                 row reads it as that run did (the ledger's
                 ``co_variation``, read with
                 :meth:`~mascope_sdk.resources.batch_peaks.BatchPeaksResource.list`);
                 None otherwise, and absent from a server that predates it.
                 ``batch_checks``: what the batch's *Read batch checks* run
                 states of that batch peak (its ``halogen_lock``,
                 ``label_twin`` and ``neutral_pair``, the ledger's
                 ``batch_checks``), where the row reads it as that run did;
                 None otherwise, and absent from a server that predates it.
                 ``batch_persistence``: where *Search untargeted* took that
                 batch peak because its peak recurs across the batch rather
                 than for its height, the ``share`` of its partition's
                 spectra the peak was in, ``n_present``, ``n_samples``, the
                 ``split`` it cleared and the reading the search elected
                 (``formula``, ``ion_formula``, ``ionization_mechanism_id``),
                 with ``tier_reasons`` - the batch's reasons about that
                 reading, the ledger's - and ``consensus_tier``, the batch
                 peak's tier, on a monoisotopic row that reads it; None
                 otherwise, and absent from a server that predates it.
                 ``batch_n_present`` and ``batch_n_samples``: the samples the
                 batch peak the row's peak sits in is in, of the samples
                 folded into its ionization mode and instrument type (the
                 batch ledger's ``partition_samples`` N for it), on every row
                 whose peak sits in a batch peak; None where it sits in none,
                 and absent from a server that predates them.
                 ``batch_flat_series``: *Read co-variation*'s reading of that
                 batch peak's trace against its partition's normaliser (the
                 ledger's ``flat_series``: ``verdict``, ``cv``, ``share``,
                 ``normaliser``, ``source_ion``), an origin flag that moves
                 no tier, on a monoisotopic row that reads the reading it was
                 read on; None otherwise, and absent from a server that
                 predates it.
                 ``batch_stamped_isotopologue_of``: the batch's *Stamp
                 isotopologues* stamp on the row's peak in this sample - the
                 parent batch peak (``batch_peak_id``, ``formula``), the
                 isotope (``label``), the track's ``share``, this sample's
                 ``stamp_source`` (``predicted`` or ``picker``) and the
                 parent's peak here (``parent_sample_peak_id``) - on any row;
                 None where the peak carries no stamp there, and absent from
                 a server that predates it.
                 ``batch_diagnostic_isotopologues``: the parent's own record
                 (the ledger's ``diagnostic_isotopologues``: each isotope line
                 predicted, found and stamped), on a monoisotopic row that
                 reads its formula and mechanism; None otherwise, and absent
                 from a server that predates it.
                 The batch's readings of that batch peak, as the ledger
                 serves them and on any row: ``batch_series`` (the series
                 record, with its ``root`` as a group member),
                 ``batch_continuity`` (the ratio-stability ``grade``,
                 ``partial``, ``stale`` and its ``detail``),
                 ``batch_known_species``, ``batch_water_ladder`` and
                 ``batch_blend``; and ``batch_groups``, every group the batch
                 peak is a member of - ``group_id``, ``kind`` (``series``,
                 ``channels``, ``co_variation``, ``check_pair``) and
                 ``members``, each with ``batch_peak_id``, ``formula``,
                 ``ion_formula``, ``ionization_mechanism_id``, ``mechanism``,
                 ``mz``, ``consensus_tier`` and ``sample_peak_id`` (this
                 sample's own peak at it, None where it holds none), a series
                 member also its ``step``. The five readings are each None
                 where the batch holds no such reading; ``batch_groups`` is
                 an empty list where the batch peak is in no group, and None
                 only where the row's peak sits in no batch peak. All six are
                 absent from a server that predates them.
                 Its ``p_correct`` is empty while the curve the run read it
                 at is provisional (``p_correct_provisional`` true), as every
                 curve that ships is today: "Calibrated confidence" in the
                 peak assignment guide, linked from :meth:`get`, says why.
                 Returns None if the response carries no record.
        :rtype: dict | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the sample or assignment is not found.
        :raises MascopeAPIError: If the API request fails.

        Example::

            assignments = mascope.peak_assignments.get("sample-123")
            top = assignments.sort_values(
                "sample_peak_intensity", ascending=False
            ).iloc[0]
            full = mascope.peak_assignments.detail(
                "sample-123", top["peak_assignment_id"]
            )
            for alternative in full["alternatives"] or []:
                print(alternative)
        """
        data = self._get(
            f"peak-assignments/sample/{sample_id}/assignment/{peak_assignment_id}"
        )
        if not data:
            return None
        return data[0]

    def assign(
        self,
        sample_id: str,
        *,
        config: AssignmentConfig | Mapping[str, Any] | None = None,
        wait: bool = True,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        timeout: float | None = DEFAULT_WAIT_TIMEOUT,
    ) -> pd.DataFrame | str | None:
        """Run the peak assignment engine on a sample.

        The server decides before it answers: it creates the run and returns
        its id, or refuses with the reason, so a refusal is an error here and
        never a wait that runs out. The run itself goes on in the background.
        With ``wait=True`` this method looks at the run every
        *poll_interval* seconds until it ends and returns its ledger, as
        :meth:`get` with its ``run_id`` does.

        A launch refused only because another request holds the sample - a
        run still folding into the batch after it reads ``completed``, or a
        fold with no run - started nothing, and the server says so
        (``claim_held``). It is sent again, with the pauses an import's chunk
        is, for about five minutes; then :class:`AssignmentInFlightError` is
        raised with ``claim_held`` True. Otherwise the request is sent once.
        If its answer is lost - a timeout, a dropped connection, a proxy's 502
        to 504 - the run may have started all the same, and sending it again
        would only be refused as already in flight, so the error says to look
        at :meth:`list_runs` first.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param config: The run's settings; the server's defaults for any left
            out (see :class:`AssignmentConfig` for the keys).
        :type config: AssignmentConfig, optional
        :param wait: Wait for the run to end and return its ledger. With
            False, return the run's id as soon as it is launched.
        :type wait: bool, optional
        :param poll_interval: Seconds between two looks at the run.
        :type poll_interval: float, optional
        :param timeout: Seconds to wait before giving up on the wait (not on
            the run); None waits as long as the run takes.
        :type timeout: float, optional
        :return: With ``wait=True``, the ledger of the finished run, one row
            per peak, its run on ``df.attrs["run"]`` (None if it assigned no
            peak). With ``wait=False``, the run's ``peak_assignment_run_id``.
        :rtype: pd.DataFrame | str | None
        :raises AssignmentInFlightError: If the sample already has a run in
            flight; it names that run. Also if another request still held the
            sample after the last send, with ``claim_held`` True.
        :raises SampleIneligibleError: If the sample cannot be assigned (a
            blank, or an unverified m/z calibration); it names the reason.
        :raises AssignmentRunError: If the run failed, with its error, or was
            cancelled.
        :raises AssignmentTimeoutError: If the run is still going after
            *timeout* seconds; it carries the run's id.
        :raises PermissionDeniedError: Without the editor role on the sample,
            or when the server has peak assignment switched off (403).
        :raises ValidationError: If a ``config`` value is refused.
        :raises MascopeConnectionError: If the answer to the launch was lost.

        Example::

            from mascope_sdk import AssignmentInFlightError

            try:
                assignments = mascope.peak_assignments.assign(
                    "sample-123", config={"run_untargeted": False}
                )
            except AssignmentInFlightError as e:
                # None when no run could be named: another request still
                # held the sample after every send (e.claim_held), or another
                # launch was creating its run at that moment
                if e.peak_assignment_run_id is not None:
                    assignments = mascope.peak_assignments.wait_for_run(
                        "sample-123", e.peak_assignment_run_id
                    )
        """
        body: dict[str, Any] = {}
        if config is not None:
            body["config"] = dict(config)

        def send() -> Any:
            return self._write(
                "POST",
                f"peak-assignments/sample/{sample_id}/assign",
                Needs("run peak assignment on", "sample", sample_id, _EDITOR),
                data=body,
            )

        try:
            # A run reads 'completed' before it folds into the batch, under
            # the sample's claim; a launch in that window started nothing and
            # goes through once the fold is done.
            data = self._past_the_claim(sample_id, send, held=_is_launch_claim_held)
        except ConflictError as e:
            raise AssignmentInFlightError(
                e.message, status_code=e.status_code, url=e.url, body=e.body
            ) from e
        except ValidationError as e:
            if not _is_ineligible(e):
                raise
            raise SampleIneligibleError(
                e.message, status_code=e.status_code, url=e.url, body=e.body
            ) from e
        except (MascopeConnectionError, ServerError) as e:
            raise _answer_lost(
                e, f"list_runs('{sample_id}') shows the run if it started"
            ) from e

        run_id = data[0]["peak_assignment_run_id"]
        logger.info("Launched peak assignment run '{}' on '{}'", run_id, sample_id)
        if not wait:
            return run_id
        return self.wait_for_run(
            sample_id, run_id, poll_interval=poll_interval, timeout=timeout
        )

    def wait_for_run(
        self,
        sample_id: str,
        run_id: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        timeout: float | None = DEFAULT_WAIT_TIMEOUT,
    ) -> pd.DataFrame | None:
        """Wait for a run to end, and return its ledger.

        For a run :meth:`assign` launched with ``wait=False``, one whose wait
        timed out, or one another launch has in flight. Looks at the sample's
        runs every *poll_interval* seconds. A look the server does not answer
        is skipped rather than raised, so the wait ends only when the run
        does, or with the run's id when *timeout* passes.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param run_id: The run's ``peak_assignment_run_id``.
        :type run_id: str
        :raises ValueError: If *run_id* is None, as an
            :class:`AssignmentInFlightError` carries when the server could
            not name the run yet.
        :param poll_interval: Seconds between two looks at the run.
        :type poll_interval: float, optional
        :param timeout: Seconds to wait; None waits as long as the run takes.
        :type timeout: float, optional
        :return: The run's ledger, as :meth:`get` with ``run_id`` returns it
            (None if it assigned no peak).
        :rtype: pd.DataFrame | None
        :raises AssignmentRunError: If the run failed, with its error, was
            cancelled, or is no longer listed.
        :raises AssignmentTimeoutError: If the run is still going after
            *timeout* seconds.
        """
        if run_id is None:
            # Waiting on None would read as a run that vanished.
            raise ValueError(
                "No run to wait for: the server could not name the run in "
                "flight yet, as another launch was creating it. "
                f"list_runs('{sample_id}') shows it once it exists."
            )
        deadline = None if timeout is None else time.monotonic() + timeout
        status: str | None = None
        while True:
            try:
                # The run waited on may be a decoy, never in the default list
                runs = self.list_runs(sample_id, include_decoys=True)
            except (MascopeConnectionError, ServerError) as e:
                # INFO: the HTTP layer has already retried; the run goes on
                logger.info("Run '{}' not looked at this time: {}", run_id, e)
            else:
                match = (
                    None
                    if runs is None
                    else runs[runs["peak_assignment_run_id"] == run_id]
                )
                if match is None or match.empty:
                    raise AssignmentRunError(sample_id, run_id, None)
                run = match.iloc[0]
                status = run["status"]
                if status == "completed":
                    return self.get(sample_id, run_id=run_id)
                if status in TERMINAL_STATUSES:
                    error = run.get("error")
                    raise AssignmentRunError(
                        sample_id,
                        run_id,
                        status,
                        error if isinstance(error, str) and error else None,
                    )
            if deadline is None:
                pause = poll_interval
            else:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssignmentTimeoutError(sample_id, run_id, status, timeout)
                pause = min(poll_interval, left)
            time.sleep(pause)

    def verify(
        self,
        sample_id: str,
        peak_assignment_id: str,
        verdict: str,
        *,
        evidence_level: str | None = None,
        note: str | None = None,
        claimed_inchikey: str | None = None,
        claimed_name: str | None = None,
        evidence_detail: str | None = None,
        independent_line: str | None = None,
    ) -> dict[str, Any]:
        """Record a person's verdict on one assignment.

        Verdicts are appended, never edited: a new verdict on the same peak,
        formula and adduct replaces the one before it as the current answer
        (stamping its ``superseded_utc``), and both are kept. The server
        snapshots the assignment's ``fit_score``, ``evidence`` and
        ``p_correct`` beside the verdict, which makes ``confirmed`` and
        ``rejected`` labels the instrument's confidence calibration is
        refitted on - except on an imported run, whose verdicts are recorded
        but kept out of that refit, since its scores are an external
        engine's. The record this returns, like every read of a verdict,
        carries ``p_correct`` null unless the curve of the run the verdict
        was recorded on is not provisional; the server keeps the value.

        Sent once: a verdict sent twice would count twice in that refit. If
        the answer is lost, look at :meth:`list_verifications` before sending
        it again.

        A confirmation may name the structure it identifies, an InChIKey and
        its name: an identification claim. The server fixes the identification
        level the verdict states in the shared scale, ``level`` and
        ``level_letter``, from its evidence and what that evidence showed
        (mapping version 3):

        - ``reference_standard`` (an authentic standard on this instrument
          with the same reagent chemistry): 1 with an ``independent_line``
          beside it, else 3c, its lift "an independent line";
        - ``msms``: ``evidence_detail`` ``library`` 2a, ``fragments`` 2b, or
          ``loss`` 3b, a class;
        - ``orthogonal``: ``separation`` 3c, ``data_and_list`` 3c, ``class``
          3b, ``context_list`` 3c, ``homologue`` 3d;
        - ``pattern``: ``split_pinned`` 4a, ``split_open`` (or none) 4c, the
          ion formula only;
        - ``visual``, a rejection, an unsure verdict: none, and the row's
          level is the engine's.

        A claim at 1, 2 or a 3 naming a candidate names its structure; a class
        claim (3b) names its class in ``claimed_name`` and no InChIKey. A
        rejection on ``reference_standard`` evidence refutes the live
        confirmation: the record names it in ``context["refutes"]``.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param peak_assignment_id: The assignment (``peak_assignment_id`` of
            :meth:`get`).
        :type peak_assignment_id: str
        :param verdict: ``confirmed`` | ``rejected`` | ``unsure``.
        :type verdict: str
        :param evidence_level: What the verdict rests on:
            ``reference_standard`` (an authentic standard) | ``msms`` (MS/MS
            or diagnostic fragments) | ``orthogonal`` (retention time and
            the like) | ``pattern`` (isotope and adduct corroboration) |
            ``visual`` (a look alone). Required to confirm.
        :type evidence_level: str, optional
        :param note: A free-text note.
        :type note: str, optional
        :param claimed_inchikey: The InChIKey of the structure a confirmation
            names. Only a confirmation names one.
        :type claimed_inchikey: str, optional
        :param claimed_name: The structure's name, with ``claimed_inchikey``;
            on a class claim, the class, alone.
        :type claimed_name: str, optional
        :param evidence_detail: What a confirmation's evidence showed, in its
            evidence level's words (above). Required on ``msms`` and
            ``orthogonal``.
        :type evidence_detail: str, optional
        :param independent_line: Beside a reference standard: ``msms``,
            ``separation`` or ``instrument`` (the same air on another
            instrument), which makes the claim level 1.
        :type independent_line: str, optional
        :return: The verification as recorded, with the scores it snapshot,
            the ``level`` and ``level_letter`` it states, and in ``context``
            the statement they were fixed from (``claim``: its evidence line
            and its lift).
        :rtype: dict[str, Any]
        :raises ValueError: If ``confirmed`` comes without an
            ``evidence_level``, an MS/MS or orthogonal confirmation without an
            ``evidence_detail``, or a confirmation that states a structure
            without a ``claimed_inchikey``; nothing is sent.
        :raises NotFoundError: If the sample has no such assignment.
        :raises ValidationError: If the verdict, the evidence level, the
            detail or the line is not one the server accepts, the InChIKey is
            not one, a structure comes with a verdict other than
            ``confirmed``, or a class claim names one.
        :raises PermissionDeniedError: Without the editor role on the sample,
            or when the server has peak assignment switched off (403).
        :raises MascopeConnectionError: If the answer was lost.

        Example::

            row = mascope.peak_assignments.get("sample-123").iloc[0]
            mascope.peak_assignments.verify(
                "sample-123",
                row["peak_assignment_id"],
                "confirmed",
                evidence_level="reference_standard",
                independent_line="msms",
                claimed_inchikey="WQZGKKKJIJFFOK-GASJEMHNSA-N",
                claimed_name="D-glucose",
            )
        """
        # The server refuses these too; said here, they cost no request.
        if verdict == "confirmed" and evidence_level is None:
            raise ValueError(
                "A 'confirmed' verdict needs an evidence_level: one of "
                "reference_standard, msms, orthogonal, pattern or visual."
            )
        if (
            verdict == "confirmed"
            and evidence_level in _EVIDENCE_DETAILS
            and evidence_detail is None
        ):
            raise ValueError(
                f"A confirmation on {evidence_level} evidence says what it showed: "
                f"give an evidence_detail, one of "
                f"{', '.join(_EVIDENCE_DETAILS[evidence_level])}."
            )
        names_structure = evidence_level == "reference_standard" or (
            evidence_level in _EVIDENCE_DETAILS
            and evidence_detail not in _CLASS_DETAILS
        )
        if verdict == "confirmed" and names_structure and claimed_inchikey is None:
            raise ValueError(
                f"A confirmation on {evidence_level} evidence names the structure "
                "it identifies: give its claimed_inchikey."
            )
        body: dict[str, Any] = {
            "peak_assignment_id": peak_assignment_id,
            "verdict": verdict,
        }
        if evidence_level is not None:
            body["evidence_level"] = evidence_level
        if note is not None:
            body["note"] = note
        if claimed_inchikey is not None:
            body["claimed_inchikey"] = claimed_inchikey
        if claimed_name is not None:
            body["claimed_name"] = claimed_name
        if evidence_detail is not None:
            body["evidence_detail"] = evidence_detail
        if independent_line is not None:
            body["independent_line"] = independent_line
        try:
            data = self._write(
                "POST",
                f"peak-assignments/sample/{sample_id}/verify",
                Needs("verify an assignment of", "sample", sample_id, _EDITOR),
                data=body,
            )
        except (MascopeConnectionError, ServerError) as e:
            raise _answer_lost(
                e,
                f"list_verifications('{sample_id}') shows the verdict if it "
                "was recorded",
            ) from e
        return data[0]

    def list_verifications(self, sample_id: str) -> pd.DataFrame | None:
        """List the verdicts recorded on a sample's assignments, newest first.

        Every verdict ever recorded, those a later one replaced included: the
        current verdict on a peak, formula and adduct is the one whose
        ``superseded_utc`` is null.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :return: A DataFrame with one row per verdict, containing:

                 - ``assignment_verification_id``
                 - ``sample_item_id``, ``sample_peak_id``
                 - ``peak_assignment_id``, ``peak_assignment_run_id``: the
                   assignment judged; null once its run has been pruned
                 - ``assigned_formula``, ``ionization_mechanism_id``: what
                   was judged on the peak
                 - ``verdict``, ``evidence_level``, ``note``
                 - ``claimed_inchikey``, ``claimed_name``: the structure a
                   confirmation names, or a class claim's class alone; null
                   on a verdict that names none
                 - ``level``, ``level_letter``: the identification level the
                   verdict states, its number and the scale's letter (``2``
                   and ``b`` for 2b), fixed when it was recorded; null where
                   it states none, and the letter null at level 1 and on a
                   verdict recorded under version 1 of the mapping
                 - ``context``: the version of the evidence-to-level mapping
                   (``level_mapping_version``) on a verdict recorded since
                   verdicts state a level; since version 2 the statement the
                   level was fixed from (``claim``: ``evidence_detail``,
                   ``independent_line``, ``evidence``, ``lift``), and on a
                   rejection on a reference standard the confirmation it
                   refuted (``refutes``)
                 - ``fit_score``, ``evidence``, ``p_correct``: the
                   assignment's scores when it was judged; ``p_correct`` is
                   null unless the curve of the verdict's run is not
                   provisional (null too when that run is gone, or the
                   verdict names none)
                 - ``verified_by``: the user's id
                 - ``verified_utc``, ``superseded_utc`` (UTC)

                 Returns None if the sample has no verdicts.
        :rtype: pd.DataFrame | None
        :raises NotFoundError: If the sample is not found.

        Example::

            verdicts = mascope.peak_assignments.list_verifications("sample-123")
            current = verdicts[verdicts["superseded_utc"].isna()]
        """
        data = self._get(f"peak-assignments/sample/{sample_id}/verifications")
        if not data:
            return None
        return _coerce_utc_columns(pd.DataFrame(data))

    def fit_aggregate(
        self, sample_id: str, formula: str, ionization_mechanism_id: str
    ) -> dict[str, Any]:
        """Score a composition against a sample: its isotope table.

        Any neutral formula and ionization mechanism, whether a run assigned
        it or not, scored as the targeted matching scores a compound
        (:meth:`~mascope_sdk.resources.matching.MatchingResource.match_compound`).
        What it is for: checking an untargeted assignment, which has no
        target ion of its own, line by line. Nothing is saved.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param formula: The neutral formula, e.g. ``"C6H12O6"`` (an
            ``assigned_formula`` of :meth:`get`).
        :type formula: str
        :param ionization_mechanism_id: The mechanism that makes its ion (an
            ``ionization_mechanism_id`` of :meth:`get`, or of
            ``mascope.ionization.list()``).
        :type ionization_mechanism_id: str
        :return: ``match_ions`` (the ion: its formula, mechanism and
            ``match`` with the ``match_score``), ``match_isotopes`` (one
            record per isotope line in m/z order: its formula, ``mz``,
            ``relative_abundance`` and the peak it matched under ``match``,
            with ``match_mz_error`` and ``match_abundance_error``) and
            ``matches`` (how many of each). Both lists are empty when no line
            matched.
        :rtype: dict[str, Any]
        :raises NotFoundError: If the sample or the mechanism is not found.
        :raises PermissionDeniedError: Without the guest role on the sample.

        Example::

            row = mascope.peak_assignments.get(
                "sample-123", source="untargeted"
            ).iloc[0]
            fit = mascope.peak_assignments.fit_aggregate(
                "sample-123",
                row["assigned_formula"],
                row["ionization_mechanism_id"],
            )
            pd.json_normalize(fit["match_isotopes"])
        """
        return self._write(
            "POST",
            f"peak-assignments/sample/{sample_id}/fit/aggregate",
            Needs("score a composition on", "sample", sample_id, "guest on the sample"),
            data={
                "assigned_formula": formula,
                "ionization_mechanism_id": ionization_mechanism_id,
            },
            # Scores and saves nothing: a read with a body.
            idempotent=True,
        )

    def verifications_for_batch(
        self,
        sample_batch_id: str,
        *,
        verdict: str | None = None,
        evidence_level: str | None = None,
        since: datetime | str | None = None,
        include_superseded: bool = False,
    ) -> pd.DataFrame | None:
        """The current verification verdicts over every sample of a batch,
        one row per judged peak, as each sample's assignment ledger shows them.

        A row is either the sample's own verdict, or a batch-level verdict
        (:meth:`~mascope_sdk.resources.batch_peaks.BatchPeaksResource.verdicts`)
        that reaches the sample: the sample's peak folded into the judged batch
        peak and claims the formula and mechanism judged, and the sample has no
        current verdict of its own on that claim. The second kind is marked
        ``borrowed``. This is the labelled record of the batch: join it to
        :meth:`get` on ``sample_item_id`` and ``sample_peak_id``.

        :param sample_batch_id: The ID of the sample batch.
        :type sample_batch_id: str
        :param verdict: Keep only ``confirmed``, ``rejected`` or ``unsure``.
        :type verdict: str, optional
        :param evidence_level: Keep only verdicts recorded on this basis:
                               ``reference_standard``, ``msms``,
                               ``orthogonal``, ``pattern`` or ``visual``.
        :type evidence_level: str, optional
        :param since: Keep only verdicts recorded at or after this moment; a
                      time without a zone is read as UTC.
        :type since: datetime | str, optional
        :param include_superseded: Also list the sample's own verdicts that a
                                   later one replaced (``superseded_utc``
                                   set). Batch-level verdicts are listed live
                                   only.
        :type include_superseded: bool, optional
        :return: A DataFrame with one row per verdict, by sample acquisition
                 time, then m/z, newest verdict first:

                 - ``sample_item_id``, ``sample_item_name``,
                   ``sample_batch_id``, ``filename``, ``datetime``,
                   ``datetime_utc``: the sample
                 - ``sample_peak_id``, ``sample_peak_mz``: the judged peak
                 - ``assigned_formula``, ``ionization_mechanism_id``: the claim
                   judged
                 - ``verdict``, ``evidence_level``, ``note``, ``context``,
                   ``verified_by``, ``verified_utc``, ``superseded_utc``
                 - ``claimed_inchikey``, ``claimed_name``, ``level``,
                   ``level_letter``: the structure a confirmation names and
                   the identification level the verdict states, as
                   :meth:`list_verifications` gives them; on a borrowed
                   level-1 claim the structure and the level only where the
                   sample was acquired inside its window
                 - ``window_start_utc``, ``window_end_utc``, ``outside_window``:
                   on a borrowed level-1 claim, the first and last
                   acquisition time it covers, and whether this sample falls
                   outside them, where its row names no structure and reads
                   the engine's level
                 - ``fit_score``, ``evidence``, ``p_correct``: the score
                   snapshot taken when the sample's own verdict was recorded;
                   null on a borrowed one. ``p_correct`` is also null unless
                   the curve of the verdict's run is not provisional, as on
                   :meth:`list_verifications`
                 - ``borrowed``: a batch-level verdict reaching the sample
                 - ``assignment_verification_id``, ``peak_assignment_id``,
                   ``peak_assignment_run_id``: on the sample's own verdict
                 - ``batch_peak_verification_id``, ``batch_peak_id``,
                   ``stale``: on a borrowed one; ``stale`` when the batch
                   peak's consensus has since left the claim judged

                 Returns None when nothing in the batch was judged.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the batch is not found.
        :raises ValidationError: If a filter value is not one the API accepts.
        :raises MascopeAPIError: If the API request fails.

        Example::

            verdicts = mascope.peak_assignments.verifications_for_batch(batch_id)
            confirmed = verdicts[verdicts["verdict"] == "confirmed"]
            own = verdicts[~verdicts["borrowed"]]
        """
        return self._verifications(
            f"peak-assignments/batch/{sample_batch_id}/verifications",
            verdict=verdict,
            evidence_level=evidence_level,
            since=since,
            include_superseded=include_superseded,
        )

    def verifications_for_dataset(
        self,
        dataset_id: str,
        *,
        verdict: str | None = None,
        evidence_level: str | None = None,
        since: datetime | str | None = None,
        include_superseded: bool = False,
    ) -> pd.DataFrame | None:
        """The current verification verdicts over every sample of a dataset,
        in one read: :meth:`verifications_for_batch` over each of its batches,
        with the same filters and columns.

        :param dataset_id: The ID of the dataset.
        :type dataset_id: str
        :return: A DataFrame with one row per verdict, as
                 :meth:`verifications_for_batch` returns. Returns None when
                 nothing in the dataset was judged.
        :rtype: pd.DataFrame | None
        :raises AuthenticationError: If authentication fails.
        :raises NotFoundError: If the dataset is not found.
        :raises ValidationError: If a filter value is not one the API accepts.
        :raises MascopeAPIError: If the API request fails.
        """
        return self._verifications(
            f"peak-assignments/dataset/{dataset_id}/verifications",
            verdict=verdict,
            evidence_level=evidence_level,
            since=since,
            include_superseded=include_superseded,
        )

    def _verifications(
        self,
        path: str,
        *,
        verdict: str | None,
        evidence_level: str | None,
        since: datetime | str | None,
        include_superseded: bool,
    ) -> pd.DataFrame | None:
        """One read of the verdicts over a batch or dataset, as a frame."""
        params: dict[str, Any] = {}
        if include_superseded:
            params["include_superseded"] = "true"
        if verdict is not None:
            params["verdict"] = verdict
        if evidence_level is not None:
            params["evidence_level"] = evidence_level
        if since is not None:
            params["since"] = (
                since.isoformat() if isinstance(since, datetime) else since
            )
        data = self._get(path, params=params)
        if not data:
            return None
        return _coerce_utc_columns(_coerce_datetime_columns(pd.DataFrame(data)))

    def import_run(
        self,
        sample_id: str,
        df: pd.DataFrame,
        *,
        engine: str,
        engine_version: str,
        tier_bands: Mapping[str, float],
        calibration: Mapping[str, Any],
        config: Mapping[str, Any] | None = None,
    ) -> str:
        """Publish an assignment run an engine outside Mascope computed.

        The run lands beside the sample's other runs: the same ledger, the
        same run selector and the same batch fold-in as a run this server
        computed, stamped with *engine*. The contract is the page
        `Publishing an assignment run
        <https://github.com/ultra-trace-systems/mascope/blob/master/docs/user/sdk/publishing-assignments.md>`_;
        this method keeps to it, and checks the frame before anything is
        sent.

        The frame holds one row per peak, the peak's ``sample_peak_id`` and
        ``role`` and its observed ``sample_peak_mz`` and
        ``sample_peak_intensity`` at least, and any other column of a row:
        ``sample_peak_tof``, ``assigned_formula``, ``ion_formula``,
        ``ionization_mechanism_id``, ``isotope_label``, ``isotope_formula``,
        ``source``, ``fit_score``, ``mz_error_ppm``, ``abundance_error``,
        ``tier``, ``engine_tier``, ``engine_level``, ``target_compound_id``,
        ``target_ion_id``, ``owner_sample_peak_id``, ``alternatives`` and
        ``provenance``. A
        frame read with :meth:`get` is one: the columns the server computes
        or looks up itself are left out, its ``owner_peak_assignment_id``
        links are sent as ``owner_sample_peak_id`` from ``iso_child`` rows
        (a reagent's isotope lines go without theirs), and its ``tier`` goes
        as ``engine_tier`` where the frame states none, as the server
        derives the tier again. Its ``level`` goes as ``engine_level`` the
        same way, as the row's own level is the server's to state. Any other
        column is left out, with a warning.

        What is checked here, so that a refusal costs no upload:

        - ``role``, ``source``, ``tier`` and ``engine_tier`` hold values of
          their vocabularies (``identified`` is read as ``assigned``),
          ``engine_level`` a code of the reference engine's scale 0.13
          (``5a``, ``5b``, ``4a`` to ``4c``, ``3a`` to ``3d``, ``2a`` to
          ``2c``) or one of its buckets, ``reagent`` and ``NA``; ``1`` is
          refused, as level 1 is a person's claim in review. ``fit_score``
          lies in 0 to 1.
        - Each peak has one row, and an ``owner_sample_peak_id`` names
          another row of the frame, from an ``iso_child`` row, and not
          another ``iso_child``.
        - A NaN in a column that may be null is sent as null. In
          ``sample_peak_mz`` or ``sample_peak_intensity`` it raises, naming
          the rows: which number stands in for a missing one is the
          caller's to say.
        - **A ``tier`` column is better left out**: the server derives each
          row's tier from its ``fit_score``, ``assigned_formula`` and the
          run's *tier_bands*. Where the frame has one, a row stating a tier
          its bare ``fit_score`` cannot reach is refused: the server reads
          the tier off the evidence, which is the fit weighted by the
          formula's plausibility and so never above it. A row the fit does
          clear goes to the server, which has the last word. A tier the
          engine reached by rules of its own goes in ``engine_tier``.

        An ``adduct`` column, notations such as ``[M+H]+``, fills in
        ``ionization_mechanism_id`` where a row has none: the mechanism of
        ``mascope.ionization.list()`` with exactly that notation, and null
        when no single one has it. A null loses nothing but the join, as the
        adduct is in ``ion_formula``.

        The rows go in as many requests as the server's caps call for, by
        row count and by bytes. The first and the last are sent once and
        not again on a lost answer, like :meth:`assign`; the ones between
        may be sent again, as the server applies each row offset once. Any
        request the server holds up behind another one on the sample (a 409
        with the code ``assignment_claim_held``, which applied nothing) is
        sent again once that one finishes. If the server refuses a request after
        the run was created, or a request between goes unanswered on every
        try, the run is deleted with its rows (:meth:`abandon_import`)
        before the error is raised, so such an import leaves no run behind.

        A frame with materially fewer rows than the sample's latest
        completed run is published all the same, with a warning: the batch
        ledger takes the sample's whole contribution from the newest run,
        so the peaks it leaves out leave the batch overview.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param df: The run's rows, one per peak.
        :type df: pd.DataFrame
        :param engine: The engine's name, as the run selector shows it.
            ``mascope``, ``mascope-copy`` and ``batch`` are the server's own.
            Name the engine, not the build: runs are kept per engine.
        :type engine: str
        :param engine_version: The engine's version.
        :type engine_version: str
        :param tier_bands: The ``assigned`` and ``candidate`` thresholds the
            engine tiered with, on the evidence scale.
        :type tier_bands: Mapping[str, float]
        :param calibration: What the engine calibrated against, as JSON of
            its own. An import bypasses the sample's m/z verification, so
            this goes on the record in its place; an engine that calibrated
            nothing says so here.
        :type calibration: Mapping[str, Any]
        :param config: The engine's run configuration, stored as it is.
            Keep the engine's own numbers for a row, such as its own
            P(correct), in the row's ``provenance`` under
            ``engine_provenance``: ``p_correct``, ``calibration`` and
            ``corroboration`` at its top level are stripped, and
            ``evidence`` and ``plausibility`` overwritten.
        :type config: Mapping[str, Any], optional
        :return: The new run's ``peak_assignment_run_id``, completed.
        :rtype: str
        :raises ImportValidationError: If the frame or the bands would be
            refused, or cannot be sent; it names the column and the rows.
            Nothing was sent.
        :raises ConflictError: If the sample has a run in flight (409).
        :raises ValidationError: If the server refused the import (422): a
            peak the sample does not have, a mechanism of the wrong
            polarity, a tier its evidence does not earn.
        :raises PermissionDeniedError: Without the editor role on the
            sample, or when the server has peak assignment switched off.
        :raises MascopeConnectionError: If the answer to the first or the
            last request was lost; it says where to look. If one between
            went unanswered, it says whether the run was abandoned.

        Example::

            peaks = mascope.samples.get_peaks("sample-123", matches=False)
            rows = my_engine.assign(peaks)  # one row per peak
            run_id = mascope.peak_assignments.import_run(
                "sample-123",
                rows,
                engine="my-engine",
                engine_version="0.3.1",
                tier_bands={"assigned": 0.75, "candidate": 0.45},
                calibration={"method": "none"},
            )
            mascope.peak_assignments.get("sample-123", run_id=run_id)
        """
        bands = _import.normalise_bands(tier_bands)
        if not isinstance(calibration, Mapping):
            raise ImportValidationError(
                "calibration must be a mapping: what the engine calibrated "
                "against, or that it calibrated nothing."
            )
        rows, sizes, labels = _import.prepare_rows(
            df, bands, self._client.ionization.list
        )
        head: dict[str, Any] = {"engine": engine, "engine_version": engine_version}
        create = {
            **head,
            "tier_bands": bands,
            "calibration": dict(calibration),
            "config": None if config is None else dict(config),
        }
        chunk: dict[str, Any] = {
            "run_id": None,
            "import_id": uuid.uuid4().hex,
            "index": 0,
            "complete": False,
        }
        # The create carries the most besides its rows; a row that fits
        # beside it fits beside any other request's.
        budget = _import.MAX_BODY_BYTES - _import.body_bytes(
            {**create, "chunk": {**chunk, "run_id": "x" * 32}, "rows": []}
        )
        _import.check_sizes(labels, sizes, budget)
        self._warn_partial(sample_id, len(rows))

        max_rows = _import.DEFAULT_MAX_ROWS
        while True:
            start = chunk["index"]
            end = _import.chunk_end(sizes, start, max_rows, budget)
            chunk["complete"] = end == len(rows)
            body = {
                **(create if chunk["run_id"] is None else head),
                "rows": rows[start:end],
                "chunk": dict(chunk),
            }
            state = self._send_import(sample_id, body)
            chunk["run_id"] = state["peak_assignment_run_id"]
            max_rows = int(state.get("max_rows_per_request") or max_rows)
            if chunk["complete"] and state.get("run_status") == "completed":
                logger.info(
                    "Imported run '{}' into '{}': {} row(s)",
                    chunk["run_id"],
                    sample_id,
                    state["rows"],
                )
                return chunk["run_id"]
            # The next chunk starts where the server says the run ends, which
            # is where this one did unless a retry got there first.
            accepted = int(state["rows"])
            if chunk["complete"] or not start < accepted <= len(rows):
                self._abandon_stopped(sample_id, chunk["run_id"])
                raise MascopeAPIError(
                    f"Import run '{chunk['run_id']}' is "
                    f"'{state.get('run_status')}' with {accepted} row(s) after "
                    f"rows {start} to {end} of {len(rows)} were sent"
                    f"{' to finish it' if chunk['complete'] else ''}; the "
                    "import was abandoned."
                )
            if accepted != end:
                logger.info(
                    "Import run '{}' holds {} row(s), not {}: carrying on from there",
                    chunk["run_id"],
                    accepted,
                    end,
                )
            chunk["index"] = accepted

    def _send_import(self, sample_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Send one request of an import, and return the import's state.

        The create and the finalize are sent once on a lost answer; the
        requests between are sent again on a transient failure, as the
        server applies a row offset once. A request the sample's claim held
        up applied nothing, and goes again. A request refused after the run
        exists abandons it, and so does a request between left unanswered.
        """
        chunk = body["chunk"]
        run_id = chunk["run_id"]
        once = run_id is None or chunk["complete"]

        def send() -> list[dict[str, Any]]:
            return self._write(
                "POST",
                f"peak-assignments/sample/{sample_id}/runs/import",
                Needs("import an assignment run into", "sample", sample_id, _EDITOR),
                data=body,
                idempotent=not once,
            )

        try:
            # An append retried after a timeout meets its first attempt still
            # running under the sample's claim; once that is done, the same
            # chunk is answered as a replay or applied. Any request may meet
            # another client's, and none applied anything.
            data = self._past_the_claim(sample_id, send)
        except (MascopeAPIError, MascopeConnectionError) as e:
            if _is_lost(e) and once:
                raise self._import_lost(e, sample_id, run_id) from e
            if run_id is None:
                raise
            # An append cannot have finished the import, so a run whose
            # append went unanswered is importing whatever became of it.
            abandoned = self._abandon_stopped(sample_id, run_id)
            if _is_lost(e):
                raise _extended(
                    e,
                    f"No answer came for a chunk of import run '{run_id}', "
                    "which cannot have finished it; "
                    + (
                        "the import was abandoned."
                        if abandoned
                        else f"abandon_import('{sample_id}', '{run_id}') "
                        "deletes it while it is 'importing'."
                    ),
                ) from e
            raise
        return data[0]

    @staticmethod
    def _past_the_claim(
        sample_id: str,
        send: Callable[[], Any],
        held: Callable[[ConflictError], bool] = _is_claim_held,
    ) -> Any:
        """*send*, sent again while another request holds the sample.

        A request the sample's claim refuses applied nothing, so sending it
        again is safe; any other answer is *send*'s own.

        :param held: Whether a 409 is that refusal: :func:`_is_claim_held`
            for the import routes' code, :func:`_is_launch_claim_held` for
            the launch's.
        """
        first, last = CLAIM_PAUSES
        for attempt in range(CLAIM_ATTEMPTS - 1):
            try:
                return send()
            except ConflictError as e:
                if not held(e):
                    raise
            pause = min(first * 2**attempt, last)
            # INFO: the request applied nothing, and goes again
            logger.info(
                "Another request on '{}' is still running; sending again in {} s",
                sample_id,
                pause,
            )
            time.sleep(pause)
        return send()

    @staticmethod
    def _import_lost(error: Exception, sample_id: str, run_id: str | None) -> Exception:
        """*error*, saying where a lost import request would show."""
        if run_id is None:
            what = (
                f"list_runs('{sample_id}') shows the run if it was created, and "
                f"abandon_import('{sample_id}', <its id>) deletes it while it "
                "is 'importing'"
            )
        else:
            what = (
                f"list_runs('{sample_id}') shows run '{run_id}' 'completed' if "
                f"the import finished, and abandon_import('{sample_id}', "
                f"'{run_id}') deletes it while it is 'importing'"
            )
        return _answer_lost(error, what)

    def _abandon_stopped(self, sample_id: str, run_id: str) -> bool:
        """Delete an import that stopped partway, if it still can.

        :return: Whether the run was deleted.
        """
        try:
            self._past_the_claim(
                sample_id, lambda: self.abandon_import(sample_id, run_id)
            )
        except MascopeError as e:
            # WARNING: the run holds the sample until retention reclaims it
            logger.warning(
                "Could not abandon import run '{}' of '{}': {}. "
                "abandon_import('{}', '{}') tries again.",
                run_id,
                sample_id,
                e,
                sample_id,
                run_id,
            )
            return False
        logger.info("Abandoned import run '{}' of '{}'", run_id, sample_id)
        return True

    def _warn_partial(self, sample_id: str, n_rows: int) -> None:
        """Warn when *n_rows* is materially fewer than the latest run holds."""
        latest = _latest_completed(self.list_runs(sample_id))
        if latest is None:
            return
        envelope = self._get_envelope(
            f"peak-assignments/sample/{sample_id}",
            params={
                "peak_assignment_run_id": latest["peak_assignment_run_id"],
                "limit": 1,
                "offset": 0,
            },
        )
        total = int(envelope.get("total") or 0)
        if n_rows < COVERAGE_WARNING_SHARE * total:
            # WARNING: the import withdraws peaks from the batch overview
            logger.warning(
                "The frame holds {} row(s) and the latest completed run of "
                "'{}' ({}) holds {}. The batch ledger takes the sample from "
                "its newest run, so the peaks the frame leaves out leave the "
                "batch overview.",
                n_rows,
                sample_id,
                latest.get("engine"),
                total,
            )

    def abandon_import(self, sample_id: str, run_id: str) -> dict[str, Any]:
        """Delete an import that never finished, with the rows it staged.

        An import that stops partway, its client gone or its answer lost,
        leaves a run ``importing``, and that run refuses every other import
        and in-app run on the sample until it ends. :meth:`import_run`
        abandons the runs the server refuses itself; this is the way out
        for the rest. Only an ``importing`` run can go: a completed one is
        ledger data, aged out by retention. Sent once.

        :param sample_id: The ID of the sample.
        :type sample_id: str
        :param run_id: The run, ``importing`` in :meth:`list_runs`.
        :type run_id: str
        :return: The abandoned run's ``peak_assignment_run_id`` and the
            ``rows`` it had staged.
        :rtype: dict[str, Any]
        :raises ConflictError: If the run is not ``importing``.
        :raises NotFoundError: If the sample has no such run.
        :raises PermissionDeniedError: Without the editor role on the
            sample, or when the server has peak assignment switched off.

        Example::

            runs = mascope.peak_assignments.list_runs("sample-123")
            for run_id in runs[runs["status"] == "importing"]["peak_assignment_run_id"]:
                mascope.peak_assignments.abandon_import("sample-123", run_id)
        """
        try:
            data = self._write(
                "DELETE",
                f"peak-assignments/sample/{sample_id}/runs/{run_id}",
                Needs("abandon an import into", "sample", sample_id, _EDITOR),
            )
        except (MascopeConnectionError, ServerError) as e:
            raise _answer_lost(
                e, f"list_runs('{sample_id}') no longer lists '{run_id}' if it went"
            ) from e
        return data[0]


def _is_ineligible(error: MascopeAPIError) -> bool:
    """Whether a 422 is the server refusing the sample, not the request.

    By the code; a server from before the code says it by naming a
    ``reason``, which a request it could not read never carries.
    """
    if error.code is not None:
        return error.code == SAMPLE_INELIGIBLE_CODE
    return "reason" in error.detail
