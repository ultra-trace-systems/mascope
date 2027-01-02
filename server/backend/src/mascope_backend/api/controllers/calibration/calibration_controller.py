"""
Calibration process controllers.

Provides endpoints and background tasks for m/z calibration
and related operations.

Tasks:
- Retrieve existing m/z calibrations by instrument or sample
- Fit and apply m/z calibration to sample files
- Calibrate individual samples, sample sets, and full batches
"""

import asyncio
import copy
import hashlib
import hmac
import json
import numbers
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import cast

from sqlalchemy import and_, func, select

import mascope_file.io as m_io
import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import acquisition_axis
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    axis_correction_ppm,
    calibration_params_factory,
    calibration_quality_issues,
    fit_quality,
    get_calibration_handler,
)
from mascope_backend.api.controllers.calibration.lib.recalibration_done import (
    REFITTED_FILES_KEY,
    offered_versions,
    read_refitted_files,
    recalibration_done,
    refitted_files,
)
from mascope_backend.api.controllers.calibration.lib.tof_calibration_transfer import (
    is_transferred_record,
    plan_transfer,
)
from mascope_backend.api.controllers.match.match_controller import match_remove_sample
from mascope_backend.api.controllers.sample.batches.status.service import (
    update_sample_batch_status,
)
from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    update_sample_file,
)
from mascope_backend.api.controllers.sample.lib.fetch_affected_sample_data import (
    fetch_affected_sample_data,
)
from mascope_backend.api.controllers.sample.lib.sample_batches_fetch import (
    fetch_sample_batch,
)
from mascope_backend.api.controllers.sample.lib.sample_file_fetch import (
    fetch_sample_file,
)
from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.lib.api_features import (
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
    raise_api_warning,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
    MzCalibrationParams,
)
from mascope_backend.api.models.calibration.config import calibration_config
from mascope_backend.api.models.sample.batches.config import sample_batch_config
from mascope_backend.api.models.sample.files.sample_file_pydantic_model import (
    SampleFileUpdate,
)
from mascope_backend.api.new.instruments.mass_curve import instrument_fixed_p3
from mascope_backend.api.new.ionization.modes.versions import move_to_current_versions
from mascope_backend.db import (
    IonizationMode,
    Sample,
    SampleBatch,
    SampleFile,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime
from mascope_backend.service_token import derive_token_secret
from mascope_backend.socket.notifications import (
    UserNotification,
    send_progress_user_notification,
)
from mascope_backend.socket.storage import redis_storage_client
from mascope_runtime.logging import SENTRY_FINGERPRINT
from mascope_signal.compute import get_sum_signal
from mascope_signal.mz_factor import STREAM_FACTORS


# Monotonic timestamp of the last emission of each distinct drift warning,
# keyed by the (instrument, threshold) pair the warning is about rather than
# by its rendered text: the two happen to correspond today, but keying on the
# display string means rewording the message silently resets every window.
# Per-process: the window the uvicorn workers share lives in Redis (see
# :func:`_drift_warning_claimed`), and this one decides only when Redis cannot
# answer.
_drift_warned_at: dict[tuple[str, float], float] = {}

#: Redis key prefix of the shared suppression window, one key per
#: (instrument, threshold) pair.
DRIFT_WARNING_KEY_PREFIX = "mascope:calibration:drift-warning:"

#: How long a drift observation waits for Redis before deciding alone. The
#: warning is a side note to a calibration that has already been applied, so
#: a slow Redis may cost it a duplicate warning but never a stalled file.
DRIFT_WARNING_REDIS_TIMEOUT_S = 1.0


def _drift_warning_key(key: tuple[str, float]) -> str:
    """
    Redis key of the shared suppression window for one warning.

    :param key: The (instrument, threshold-ppm) pair being suppressed.
    :return: The key, threshold rendered as the warning text renders it.
    """
    instrument, limit = key
    return f"{DRIFT_WARNING_KEY_PREFIX}{limit:g}:{instrument}"


def _drift_warning_due(key: tuple[str, float], now: float) -> bool:
    """
    Whether ``key`` is outside its suppression window, recording it if so.

    :param key: The (instrument, threshold-ppm) pair being suppressed.
    :param now: Current monotonic time in seconds.
    :return: True when the warning should be emitted.
    """
    last = _drift_warned_at.get(key)
    if (
        last is not None
        and now - last < calibration_config.ACQUISITION_DRIFT_WARNING_INTERVAL_S
    ):
        return False
    _drift_warned_at[key] = now
    return True


async def _drift_warning_claimed(key: tuple[str, float]) -> bool:
    """
    Whether this worker may emit the warning for ``key``, claiming it if so.

    The backend runs one uvicorn worker per two CPU cores, and a window kept
    per process let every one of them warn once a day: dozens of warnings a
    day for one instrument on a large server. The window is one Redis key
    with the interval as its expiry, set only if absent, so of all the
    workers that observe the drift within a day exactly one warns.

    When Redis does not answer within :data:`DRIFT_WARNING_REDIS_TIMEOUT_S`,
    or fails, the worker's own window decides instead: the warning may repeat
    once per worker, as it did before the window was shared, but a Redis
    fault never disturbs the calibration it follows nor silences the warning.

    :param key: The (instrument, threshold-ppm) pair being suppressed.
    :return: True when the warning should be emitted.
    """
    interval_s = calibration_config.ACQUISITION_DRIFT_WARNING_INTERVAL_S
    try:
        claimed = await asyncio.wait_for(
            redis_storage_client.client.set(
                _drift_warning_key(key),
                "1",
                ex=max(1, int(interval_s)),
                nx=True,
            ),
            timeout=DRIFT_WARNING_REDIS_TIMEOUT_S,
        )
    except Exception:
        # No log line: it would land in monitoring as one more warning per
        # file, exactly the repetition this window exists to stop.
        return _drift_warning_due(key, time.monotonic())
    return bool(claimed)


async def clear_drift_suppression(instrument: str | None) -> None:
    """
    Forget every suppression window recorded for one instrument.

    Called when a manual recalibration discards a carried drift marker (see
    :func:`carry_acquisition_drift`): the warning that opened the window
    described the fit the operator has just overruled, so leaving the entry in
    place would let a genuine drift on the same instrument go unreported for
    the rest of the day. Every threshold is dropped, because the class limit
    a stale entry was keyed under is not necessarily the one the next
    observation will use.

    Both windows are cleared: the shared one in Redis, for every worker, and
    this worker's own, which decides when Redis cannot answer. A sibling's
    own window is left as it is; it only decides while Redis is failing.

    :param instrument: Instrument the recalibrated file was acquired on.
        A missing name is never recorded as a window, so nothing to clear.
    """
    if not instrument:
        return
    for key in [key for key in _drift_warned_at if key[0] == instrument]:
        del _drift_warned_at[key]
    limits = {
        calibration_config.ACQUISITION_DRIFT_WARNING_PPM,
        calibration_config.TOF_ACQUISITION_DRIFT_WARNING_PPM,
    }
    try:
        await asyncio.wait_for(
            redis_storage_client.client.delete(
                *(_drift_warning_key((instrument, limit)) for limit in limits)
            ),
            timeout=DRIFT_WARNING_REDIS_TIMEOUT_S,
        )
    except Exception:
        # The shared window then runs out by itself within a day; the
        # recalibration it follows has been applied either way.
        pass


def acquisition_drift_limit_ppm(filename: str) -> float:
    """
    Drift-warning threshold for the file's instrument class.

    :param filename: Sample filename the fit belongs to.
    :return: Threshold in ppm: ``TOF_ACQUISITION_DRIFT_WARNING_PPM`` for TOF
        files (a TOF mass axis wanders tens of ppm in normal operation), the
        tighter ``ACQUISITION_DRIFT_WARNING_PPM`` otherwise.
    """
    try:
        instrument_type = m_name.get_instrument_type(filename)
    except ValueError:
        instrument_type = None
    if instrument_type == "tof":
        return calibration_config.TOF_ACQUISITION_DRIFT_WARNING_PPM
    return calibration_config.ACQUISITION_DRIFT_WARNING_PPM


def _is_tof(filename: str) -> bool:
    """Whether a sample file is a TOF's, by its instrument type."""
    try:
        return m_name.get_instrument_type(filename) == "tof"
    except ValueError:
        return False


def acquisition_drift_ppm(fit: dict | None, limit_ppm: float) -> float | None:
    """
    The fit's pre-calibration m/z error when it exceeds the drift threshold.

    :param fit: Fit dict (with the ``quality`` block when available).
    :param limit_ppm: Class threshold from :func:`acquisition_drift_limit_ppm`.
    :return: Signed pre-calibration error in ppm, or None when within the
        limit or unknown.
    """
    quality = (fit or {}).get("quality") or {}
    pre_fit = quality.get("pre_fit_mz_error_ppm")
    if pre_fit is None:
        return None
    if abs(pre_fit) <= limit_ppm:
        return None
    return pre_fit


async def warn_on_acquisition_drift(
    fit: dict | None, instrument: str | None, filename: str
) -> None:
    """
    Report acquisition-side m/z drift after a fit has been applied.

    The one-point fit silently corrects however far off the instrument writes
    its m/z axis, so a drifting instrument keeps producing green results while
    its internal calibration degrades. When the fit's pre-calibration error
    exceeds the instrument class's drift threshold, log at WARNING - exported
    to error monitoring as operator signal that the instrument needs retuning.
    (The persisted record carries the ``acquisition_drift`` flag for the
    sample browser's badge - see ``calibration_mz_apply``.)

    Whether the error belongs to the instrument rather than to the fit being
    replaced is not decided here: :func:`carry_acquisition_drift` decides it
    once, for the badge and this warning alike, and the caller passes on the
    fits it declined to attribute.

    Monitoring groups this warning per (instrument, threshold) - the same key
    the suppression window uses - rather than by call site, which is what it
    does for warnings by default: each drifting instrument needs its own
    retuning, so each gets its own issue. The text names the instrument but
    not the observed magnitude, which wanders file-to-file; the exact
    per-file magnitude follows at INFO.

    Each (instrument, threshold) pair warns at most once per
    ``ACQUISITION_DRIFT_WARNING_INTERVAL_S`` across all backend workers (see
    :func:`_drift_warning_claimed`).
    Drift persists until someone retunes the instrument, so warning per
    affected file says nothing the first one did not and buries unrelated
    errors under hundreds of repeats a day. A warning that cannot name its
    instrument is never suppressed, and the INFO detail line never is.

    The window is not a magnitude tracker: because the text omits the ppm
    value, drift that worsens inside the window raises no new warning. The
    per-file INFO line carries the magnitude for that.

    :param fit: Applied fit dict (with the ``quality`` block when available).
    :param instrument: Instrument name for the warning message.
    :param filename: Sample filename: selects the class threshold, and is
        logged at INFO for drill-down.
    """
    limit = acquisition_drift_limit_ppm(filename)
    pre_fit = acquisition_drift_ppm(fit, limit)
    if pre_fit is None:
        return
    message = (
        f"Acquisition m/z drift beyond {limit:g} ppm on instrument "
        f"'{instrument or 'unknown'}'. The applied calibration corrects it, "
        "but the instrument's internal m/z calibration likely needs retuning."
    )
    # An unattributable warning is never suppressed. With no instrument name
    # every such warning shares one key, so collapsing them would let the
    # first drifting instrument hide every other one for a full day - the
    # opposite of what the window is for.
    if not instrument or await _drift_warning_claimed((instrument, limit)):
        fingerprint = f"acquisition-drift:{instrument or 'unknown'}:{limit:g}"
        runtime.logger.bind(**{SENTRY_FINGERPRINT: [fingerprint]}).warning(message)
    # The per-file detail is unconditional: it never reaches monitoring, and
    # it is what the drill-down needs to see every affected file, including
    # those acquired while the warning itself is suppressed.
    runtime.logger.info(
        f"Acquisition drift detail: file '{filename}' was {pre_fit:+.2f} ppm "
        "off before calibration."
    )


#: Record statuses of a fit that was applied to the file's m/z axis: ``ok``
#: cleared the quality bar, ``poor`` did not (see :func:`calibration_mz_apply`).
APPLIED_STATUSES = ("ok", "poor")


def is_unfitted_record(record: dict | None) -> bool:
    """
    Whether a calibration record describes the acquisition's own axis.

    The file converter stores a TOF file's acquisition coefficients as its
    record, stamped ``status: "unfitted"`` at registration (see
    ``create_sample_file``). Records registered before that stamp are the
    converter's bare ``{"mode": <int>, "par": [...]}``: every applied fit has
    carried ``verified`` since the key was introduced, and a fit's record
    carries its ``quality``, so a record with the converter's shape and
    neither of those is a converter record too.

    :param record: A ``sample_file.mz_calibration`` record, if any.
    :return: True for a converter record, False otherwise (including None).
    """
    if not record:
        return False
    if record.get("status") == "unfitted":
        return True
    return (
        not {"status", "verified", "quality"} & record.keys()
        and isinstance(record.get("mode"), int)
        and "par" in record
    )


def previous_fit_moved_the_axis(previous: dict | None) -> bool:
    """
    Whether the calibration already on the file rescaled its stored m/z axis.

    An applied fit is persisted with a status in :data:`APPLIED_STATUSES`
    (see :func:`calibration_mz_apply`) - whether or not it cleared the quality
    bar, it moved the axis. A calibration the pipeline gave up on leaves a
    marker record instead (``status: "failed"``, ``verified: False``) and a
    converter record (:func:`is_unfitted_record`) describes the acquisition
    axis; neither has touched it, so the file still sits on the axis it was
    acquired with. A transfer from neighbouring files (``status:
    "transferred"``) moved it as a fit does. Any other record is treated as
    applied unless it says it is unverified: the cost of being wrong that way is one drift observation
    not raised, against a badge that blames the instrument for a fit which
    displaced the axis.

    :param previous: The record being replaced, if any.
    :return: True when the stored m/z axis reflects the previous fit.
    """
    if not previous or is_unfitted_record(previous):
        return False
    status = previous.get("status")
    if status in APPLIED_STATUSES:
        return True
    return status != "failed" and previous.get("verified") is not False


def _clear_carried_marker(
    fit: dict, previous: dict | None, cleared_by: int | None
) -> bool:
    """
    Drop the previous record's drift marker on an operator's authority.

    ``drift_cleared_at``/``drift_cleared_by`` go on the new record, so a
    marker that vanished can still be traced to the operator and the moment it
    was overruled rather than looking like it was never there. A record with
    no marker to drop is left alone - there is nothing to account for.

    :param fit: Fit dict about to be persisted (mutated in place).
    :param previous: The record being replaced, if any.
    :param cleared_by: User id recorded on the clear, when known.
    :return: True when a marker was actually dropped.
    """
    if not (previous or {}).get("acquisition_drift"):
        return False
    fit.update(
        {
            "drift_cleared_at": datetime.now(timezone.utc).isoformat(),
            "drift_cleared_by": cleared_by,
        }
    )
    return True


def carry_acquisition_drift(
    fit: dict,
    previous: dict | None,
    filename: str,
    manual: bool = False,
    cleared_by: int | None = None,
) -> bool:
    """
    Stamp the acquisition-drift marker on a fit about to be persisted.

    The marker is decided here and nowhere else: any marker or audit field the
    incoming fit arrived with is dropped first, because ``/mz_apply`` takes
    its fit dict straight off the request body and persists unknown keys
    verbatim.

    A pre-fit error is an acquisition-side observation only while the stored
    axis is still the acquisition axis. Once a fit has been applied, every
    later fit measures its residual against the axis *that* fit set. Which of
    the two the fit at hand is deciding for depends on who asked for it:

    - **Automatic pipeline recalibration** (the default). Drift is a property
      of how the file was acquired, not of the last fit: a re-calibration runs
      on the already-corrected axis and sees a near-zero pre-fit error, which
      must not clear the marker, so the previous record's marker is carried
      forward. The marker still clears when :func:`reset_mz_calibration`
      (which restores the acquisition axis) clears the whole record, or when
      the carried magnitude no longer exceeds the class threshold - so records
      flagged under a since-loosened threshold shed the marker on their next
      recalibration.
    - **Manual recalibration** (``manual=True``: an operator applying a fit
      from the calibration dialog) **of a file a fit has already been applied
      to**. The carry rests on the assumption that the fit which raised the
      flag was correct, and a human recalibrating is an assertion that it was
      not - so the carried marker is dropped. No new marker is raised from
      this fit either: its pre-fit error is the overruled fit's residual, the
      very error the operator is here to correct. That distinction is what the
      reported case turns on. A mis-calibration displaces the axis by roughly
      the bogus correction it applied, so the recalibration meant to retract
      the marker measures that displacement as its own pre-fit error and would
      re-raise the flag - quoting the operator's own bad correction as the
      instrument's drift, and leaving the badge amber until a *second*
      recalibration finally runs on a correct axis.
    - **Manual calibration of a file still on its acquisition axis** (no
      previous fit, or only a failure marker - and every calibration after
      :func:`reset_mz_calibration` restores the axis). The pre-fit error means
      what it says, so a drifting instrument is flagged exactly as the
      automatic pipeline flags it. This is also how a marker cleared by
      mistake is recovered: reset the calibration and let it be observed
      again.

    **A TOF fit that knows its acquisition axis** (``acquisition_axis`` or
    ``acquisition_offsets`` on the record, :mod:`.lib.acquisition_axis`)
    is decided on neither of those: its marker is read from the raw-axis
    offset of the lines it kept (``acquisition_axis.axis_offset_ppm``), the
    value the calibration trend serves. That offset is the acquisition axis
    read at the fit's index of each line, whichever axis the fit ran on, so
    it is an observation of the instrument on a refit as on a first fit, and
    the record keeps what it is read from through every refit: nothing is
    carried, and no threshold decides what is remembered. It is raised when
    the offset is past the class threshold and dropped when it is not; an
    operator's recalibration that drops a marker records the clear as above.

    :param fit: Fit dict about to be persisted (mutated in place).
    :param previous: The record being replaced, if any.
    :param filename: Sample filename, selects the class drift threshold.
    :param manual: Whether an operator requested this calibration.
    :param cleared_by: User id recorded on a manual clear, when known.
    :return: True when a carried marker was dropped by a manual
        recalibration - the caller uses it to retire the stale warning
        suppression that marker's episode left behind.
    """
    for key in (
        "acquisition_drift",
        "acquisition_drift_ppm",
        "drift_cleared_at",
        "drift_cleared_by",
    ):
        fit.pop(key, None)
    limit = acquisition_drift_limit_ppm(filename)
    raw = (
        acquisition_axis.axis_offset_ppm(fit)
        if acquisition_axis.knows_raw_axis(fit)
        else None
    )
    if raw is not None:
        if abs(raw) > limit:
            fit.update({"acquisition_drift": True, "acquisition_drift_ppm": raw})
            return False
        if manual:
            return _clear_carried_marker(fit, previous, cleared_by)
        return False
    if manual and previous_fit_moved_the_axis(previous):
        return _clear_carried_marker(fit, previous, cleared_by)
    drift = acquisition_drift_ppm(fit, limit)
    if drift is not None:
        fit.update({"acquisition_drift": True, "acquisition_drift_ppm": drift})
        return False
    if not (previous or {}).get("acquisition_drift"):
        return False
    if manual:
        return _clear_carried_marker(fit, previous, cleared_by)
    carried = (previous or {}).get("acquisition_drift_ppm")
    if carried is None:
        # Records written before the magnitude field: the previous fit's
        # own pre-fit error is the observation that raised the flag.
        carried = ((previous or {}).get("quality") or {}).get("pre_fit_mz_error_ppm")
    if carried is not None and abs(carried) <= limit:
        return False
    fit.update({"acquisition_drift": True, "acquisition_drift_ppm": carried})
    return False


#: Purpose label of the key that seals fits (see :func:`seal_fit`).
_FIT_SEAL_PURPOSE = "calibration-fit-seal"

#: Issue recorded for a fit whose statistics this server cannot vouch for.
UNSEALED_FIT_ISSUE = {
    "code": "unsealed",
    "message": (
        "The fit statistics were not computed by this server for this file, "
        "so the fit cannot be judged."
    ),
}


def _canonical(value):
    """Numbers as floats, so a JSON round trip (``1.0`` -> ``1``) keeps the seal."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, numbers.Real):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    return str(value)


def _fit_seal(fit: dict, filename: str) -> str:
    """HMAC over what the verdict rests on: the file, the model and its quality.

    The model of a file calibrated stream by stream is its streams' factors
    as well (``mascope_signal.mz_factor``). They join what is sealed only
    where a fit carries them, so a fit of one factor is sealed as it was.
    """
    sealed = {
        "filename": filename,
        "mode": fit.get("mode"),
        "par": fit.get("par"),
        "quality": fit.get("quality"),
    }
    if fit.get(STREAM_FACTORS) is not None:
        sealed[STREAM_FACTORS] = fit[STREAM_FACTORS]
    payload = json.dumps(_canonical(sealed), sort_keys=True)
    key = derive_token_secret(_FIT_SEAL_PURPOSE).encode("utf-8")
    return hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def seal_fit(fit: dict, filename: str) -> None:
    """
    Mark a fit's parameters and quality block as computed by this server.

    ``/mz_apply`` takes the fit back from the client, and the verdict is
    decided from the quality block the fit carries - so without a seal, a
    client could edit that block and have a poor fit stored verified with no
    acceptance on record. :func:`stamp_quality_verdict` only judges a fit
    whose seal checks out, for the file it was fitted on.

    :param fit: Fit dict as ``calibration_mz_fit`` returns it (mutated).
    :param filename: Sample filename the fit was computed for.
    """
    fit["seal"] = _fit_seal(fit, filename)


def fit_seal_valid(fit: dict, filename: str) -> bool:
    """
    Whether ``fit`` carries this server's seal for ``filename``, unaltered.

    Must be checked before the fit is applied: the Orbitrap apply trims its
    parameters, which the seal covers.

    :param fit: Fit dict to check.
    :param filename: Sample filename the fit is being applied to.
    :return: True for a sealed, unmodified fit.
    """
    seal = fit.get("seal")
    if not isinstance(seal, str):
        return False
    return hmac.compare_digest(seal, _fit_seal(fit, filename))


def calibration_quality_gate() -> str:
    """
    What a calibration below the quality bar does on this deployment.

    Read from ``calibration_quality_gate`` in the runtime ``[backend]``
    config: ``"warn"`` (the default) stores it verified, ``"enforce"`` keeps
    it out of matching and peak assignment. See :func:`stamp_quality_verdict`.

    :return: ``"warn"`` or ``"enforce"``.
    """
    return getattr(runtime.config, "calibration_quality_gate", "warn")


def stamp_quality_verdict(
    fit: dict,
    filename: str,
    accept: bool = False,
    accepted_by: int | None = None,
    sealed: bool = False,
) -> list[dict]:
    """
    Decide ``status`` and ``verified`` for a fit about to be persisted.

    A fit that misses the quality bar (:func:`calibration_quality_issues`) is
    still applied - it is usually closer than the acquisition axis - and is
    stored ``status: "poor"`` with the reasons, so the badge shows it. The
    deployment's :func:`calibration_quality_gate` decides ``verified``, which
    is what matching and peak assignment read as "this file's mass axis is
    right":

    - ``"warn"``: verified. The sample is matched and assigned as before;
      the record and the badge say the fit is below the bar. The gate
      applied is recorded as ``quality_gate``.
    - ``"enforce"``: unverified, which keeps the file out of matching and
      assignment until someone looks at it. An operator who has looked at
      the fit in the calibration dialog can apply it anyway (``accept``); the
      record then turns ``verified`` and names who accepted it and when.

    Everything this decides is dropped from the incoming dict first:
    ``/mz_apply`` takes the fit straight off the request body and persists
    unknown keys verbatim. So is a transfer's account of its sources
    (``transfer``): a fit judged here is a fit of the file itself, and only
    :func:`calibration_mz_transfer` writes a transfer. For the same reason the quality block is only
    judged when the fit is ``sealed`` (see :func:`fit_seal_valid`); an
    unsealed fit gets :data:`UNSEALED_FIT_ISSUE` instead, and is treated as
    any other fit below the bar.

    :param fit: Fit dict about to be persisted (mutated in place).
    :param filename: Sample filename, selects the instrument-class bounds.
    :param accept: Whether an operator accepted the fit regardless of issues.
    :param accepted_by: User id recorded on an acceptance, when known.
    :param sealed: Whether the fit's seal was valid before it was applied.
    :return: The quality issues found; empty when the fit cleared the bar.
    """
    for key in (
        "quality_issues",
        "quality_gate",
        "accepted_at",
        "accepted_by",
        "seal",
        "transfer",
    ):
        fit.pop(key, None)
    if sealed:
        issues = calibration_quality_issues(fit.get("quality"), filename)
    else:
        issues = [dict(UNSEALED_FIT_ISSUE)]
    gate = calibration_quality_gate()
    fit.update(
        {
            "status": "poor" if issues else "ok",
            "verified": not issues or accept or gate != "enforce",
            "quality_issues": issues,
            "quality_gate": gate,
        }
    )
    if issues and accept:
        fit.update(
            {
                "accepted_at": datetime.now(timezone.utc).isoformat(),
                "accepted_by": accepted_by,
            }
        )
    return issues


@dataclass(frozen=True)
class ClearedMzCalibration:
    """A sample file's m/z calibration as :func:`reset_mz_calibration` found it.

    Both of its records, as they were before the reset cleared them, for
    :func:`restore_mz_calibration` to put back.
    """

    #: The record in the file's ``.props``: the factor its m/z axes were on,
    #: and each scan stream's where it was calibrated stream by stream.
    stored: dict | None
    #: The database record: the same fit, with its quality verdict and
    #: acquisition-drift markers beside it.
    recorded: dict | None


async def reset_mz_calibration(sample_file) -> ClearedMzCalibration | None:
    """
    Restore a sample file's acquisition m/z axis and clear its calibration.

    Orbitrap calibration is cumulative: every apply rescales the stored m/z
    axes in place and tracks the running factor (zarr props + the database
    record), so a re-processed file silently keeps its previous calibration.
    Dividing by the stored factor restores the acquisition axis exactly,
    after which the pipeline calibrates from scratch like a fresh upload. A
    file calibrated stream by stream is taken back the same way: a fit that
    names no stream moves each stream from its own factor to the one given.

    TOF fits are absolute (the m/z axis is recomputed from the invariant TOF
    axis on every apply), so there is nothing to reset for them.

    :param sample_file: Sample file ORM/DTO object with ``sample_file_id``,
        ``filename`` and ``mz_calibration``.
    :return: What the reset cleared, for :func:`restore_mz_calibration`;
        None when there was nothing to reset.
    """
    if m_name.get_instrument_type(sample_file.filename) != "orbi":
        return None
    stored = m_io.read_props(sample_file.filename).get("mz_calibration")
    cleared = ClearedMzCalibration(
        stored=copy.deepcopy(stored),
        recorded=copy.deepcopy(sample_file.mz_calibration),
    )
    factor = ((stored or {}).get("par") or {}).get("calibration_factor")
    if factor:
        calibration_handler = get_calibration_handler(
            filename=sample_file.filename, calibration_params=None, notification=None
        )
        await calibration_handler.apply(
            {
                "mode": "one-point",
                "par": {
                    "old_factor": factor,
                    "old_factor_scaling": 1.0 / factor,
                    "calibration_factor": 1.0,
                },
            }
        )
    if stored is None and sample_file.mz_calibration is None:
        return None
    m_io.update_props(sample_file.filename, {"mz_calibration": None})
    sample_file.mz_calibration = None
    await update_sample_file(
        sample_file.sample_file_id, SampleFileUpdate(**sample_file.to_dict())
    )
    runtime.logger.info(
        f"Reset m/z calibration for '{sample_file.filename}' to the acquisition axis."
    )
    return cleared


async def restore_mz_calibration(sample_file, cleared: ClearedMzCalibration) -> None:
    """
    Put back the m/z calibration :func:`reset_mz_calibration` cleared.

    For a re-processing that reset a file's calibration and then stopped
    before anything else of the file changed: the samples it keeps were
    matched on the calibrated axis, so the axis and both records go back to
    what those matches were made on.

    The factor goes back on by the handler that took it off, from the
    acquisition axis the reset left. A store detected per scan stream has
    each stream moved to the factor the record names for it and its rows
    placed from their readings again, where they were before the reset
    (``OrbiCalibrationHandler._apply_per_stream``); a store detected whole
    is rescaled by the file's factor. The apply writes the ``.props`` record
    as it writes any fit's, which is the record cleared, less what of it the
    store cannot hold: a stream it does not tell apart. A record with no
    factor - a failed calibration's marker - moved nothing and is written
    back as it was. So is the database record, which carries the quality
    verdict and the drift markers beside the fit.

    :param sample_file: Sample file ORM/DTO object with ``sample_file_id``,
        ``filename`` and ``mz_calibration``, as the reset left it.
    :param cleared: What :func:`reset_mz_calibration` returned for it.
    :raises Exception: If an axis or a record cannot be written.
    """
    filename = sample_file.filename
    stored = cleared.stored
    factor = ((stored or {}).get("par") or {}).get("calibration_factor")
    if factor:
        fit = copy.deepcopy(stored)
        fit["par"].update(old_factor=1.0, old_factor_scaling=factor)
        calibration_handler = get_calibration_handler(
            filename=filename, calibration_params=None, notification=None
        )
        await calibration_handler.apply(fit)
    else:
        m_io.update_props(filename, {"mz_calibration": stored})
    sample_file.mz_calibration = copy.deepcopy(cleared.recorded)
    await update_sample_file(
        sample_file.sample_file_id, SampleFileUpdate(**sample_file.to_dict())
    )
    runtime.logger.info(
        f"Restored the m/z calibration of '{filename}' after its reset."
    )


def _user_rooms(user_id: int | None) -> list:
    """The rooms a calibration's progress goes to: the user's who asked for
    it, and none when nobody did. A run without a user - a maintenance script
    such as ``recalibrate_tof`` - has nobody to tell, and a room of None is
    refused by the emitter, which failed the calibration with it."""
    return [user_id] if user_id is not None else []


@api_controller()
async def get_mz_calibration(
    instrument: str | None = None,
    sample_item_id: str | None = None,
):
    """
    Retrieve the m/z calibration for a given instrument or sample item ID.

    :param instrument: (Optional) The instrument name.
    :type instrument: str, optional
    :param sample_item_id: (Optional) The sample item ID.
    :type sample_item_id: str, optional
    :return: The m/z calibration for the given parameters.
    :rtype: dict
    """
    async with async_session() as session:
        stmt = select(Sample.mz_calibration)
        if instrument:
            stmt = select(Sample.mz_calibration).where(
                and_(
                    Sample.instrument == instrument,
                    Sample.mz_calibration.isnot(None),
                    Sample.datetime_utc
                    == select(func.max(Sample.datetime_utc))
                    .where(
                        and_(
                            Sample.instrument == instrument,
                            Sample.mz_calibration.isnot(None),
                        )
                    )
                    .scalar_subquery(),
                )
            )
        elif sample_item_id:
            stmt = stmt.filter(Sample.sample_item_id == sample_item_id)

        result = await session.execute(stmt)
        mz_calibration = result.scalars().first()

    return {
        "message": "m/z calibration retrieved successfully.",
        "data": {"mz_calibration": mz_calibration} if mz_calibration else {},
    }


@api_controller()
async def get_default_calibration_params(sample_item_id: str) -> dict:
    """
    Instrument-appropriate default m/z calibration parameters for a sample.

    The UI calibration dialog seeds its parameter fields from this, so an
    Orbitrap sample starts from the same instrument defaults the automatic
    pipeline uses instead of one hardcoded parameter set.

    :param sample_item_id: ID of the sample item.
    :type sample_item_id: str
    :raises NotFoundException: If the sample is not found.
    :return: Dict with the default parameter values under ``data.params``.
    :rtype: dict
    """
    sample = await fetch_sample(sample_item_id)
    params = calibration_params_factory(filename=sample.filename)
    return {
        "message": "Default calibration parameters retrieved successfully.",
        "data": {"params": params.model_dump()},
    }


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def calibration_mz_fit(
    sample_item_id: str,
    mz_calibration_params: MzCalibrationParams,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """
    Fit m/z calibration parameters for a sample without applying them.

    Fits calibration parameters and collects affected sample data
    for reload events, but does not write calibration to the sample file.

    Steps:
    - Retrieve sample and ionization mode
    - Validate calibration collection is present
    - Fetch affected sample and batch IDs for reload events
    - Build calibration parameters and run the fit
    - Raise ApiException or warning if fit returns error or warning
    - Return fit result with notification data

    :param sample_item_id: ID of the sample item
    :type sample_item_id: str
    :param mz_calibration_params: Calibration parameters
    :type mz_calibration_params: MzCalibrationParams
    :param independent_transaction: Whether to run as independent transaction
    :type independent_transaction: bool
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking
    :type process_id: str | None, optional
    :param parent_id: Parent process ID for tracking
    :type parent_id: str | None, optional
    :raises NotFoundException: If sample, ionization mode or calibration
        collection not found
    :raises ApiException: If m/z fitting fails or produces a warning
    :return: Dict with fit data, message and notification data
    :rtype: dict
    """
    # --- Retrieve and validate sample and ionization mode ---
    sample = await fetch_sample(sample_item_id)
    async with async_session() as session:
        ionization_mode = await session.get(IonizationMode, sample.ionization_mode_id)
        if not ionization_mode:
            raise NotFoundException(
                f"Ionization mode with ID '{sample.ionization_mode_id}' not found"
            )

    # Check if calibration collection is present
    if not ionization_mode.calibration_collection_id:
        raise NotFoundException(
            "Calibration collection not found for ionization mode "
            f"'{ionization_mode.ionization_mode_id}'"
        )

    # --- Fetch affected samples for reload events ---
    (
        affected_sample_item_ids,
        affected_sample_batch_ids,
        *_,
    ) = await fetch_affected_sample_data(sample_file_ids=[sample.sample_file_id])

    # --- Prepare progress user notification ---
    notification = UserNotification(
        process_id=process_id or gen_id(8),
        parent_id=parent_id,
        type="calibration_mz_fit",
        status="pending",
        message=f"m/z fitting sample '{sample.sample_item_name}'.",
        data={
            "sample_item_id": sample_item_id,
            "filename": sample.filename,
            "_room_ids": _user_rooms(user_id),
            "_user_id": user_id,
        },
    )

    # --- Run m/z fit ---
    default_calibration_params = calibration_params_factory(filename=sample.filename)
    resolved_mz_params = mz_calibration_params.with_defaults(default_calibration_params)

    calibration_parameters = CalibrationFitParams(
        calibration_collection_id=ionization_mode.calibration_collection_id,
        ionization_mechanism_ids=ionization_mode.ionization_mechanism_ids,
        polarity=ionization_mode.ionization_mode_polarity,
        fixed_p3=await instrument_fixed_p3(sample.filename),
        **resolved_mz_params.model_dump(),
    )
    calibration_handler = get_calibration_handler(
        sample.filename, calibration_parameters, notification
    )
    await calibration_handler.fit()
    calibration_data = calibration_handler.to_dict()
    if calibration_data.get("fit") is not None:
        # Travels inside the fit dict through apply into the persisted
        # sample_file.mz_calibration record.
        calibration_data["fit"]["quality"] = fit_quality(
            calibration_data.get("stats"), calibration_parameters
        )
        if calibration_data["fit"]["quality"] is not None:
            calibration_data["fit"]["quality"]["axis_correction_ppm"] = (
                axis_correction_ppm(calibration_data["fit"])
            )
            if calibration_handler.segments is not None:
                # A file fitted stream by stream: how each stream of the
                # sample's polarity came by its factor
                calibration_data["fit"]["quality"]["segments"] = (
                    calibration_handler.segments
                )
            if calibration_handler.calibrant_cap is not None:
                # The cap on the calibrants' brightness that was in effect,
                # and how many it left out
                calibration_data["fit"]["quality"]["calibrant_cap"] = (
                    calibration_handler.calibrant_cap
                )
            if calibration_handler.offset is not None:
                # An Orbitrap fit: the offset its calibrants carry beside the
                # factor, reported and not applied
                calibration_data["fit"]["quality"]["offset"] = (
                    calibration_handler.offset
                )
            if calibration_handler.fitted_on is not None:
                # A TOF fit: its points, span, collection version, model and
                # node version, sealed with the rest of the block
                calibration_data["fit"]["quality"].update(calibration_handler.fitted_on)
        # A preview for the calibration dialog, so the operator sees what the
        # fit would be stored as before applying it. Apply decides again from
        # the quality block rather than trusting this.
        calibration_data["fit"]["quality_issues"] = calibration_quality_issues(
            calibration_data["fit"]["quality"], sample.filename
        )
        # Also a preview: whether saving such a fit keeps the sample out of
        # matching, which is what the dialog offers acceptance for.
        calibration_data["fit"]["quality_gate"] = calibration_quality_gate()
        seal_fit(calibration_data["fit"], sample.filename)

    # --- Build shared notification payload ---
    notification_data = {
        "affected_sample_item_ids": affected_sample_item_ids,
        "affected_sample_batch_ids": affected_sample_batch_ids,
        "sample_item_id": sample_item_id,
        "sample_file_id": sample.sample_file_id,
        "filename": sample.filename,
    }
    tech_message = {"data": calibration_data, "_notification_data": notification_data}

    # --- Handle fit errors and warnings ---
    if calibration_data["error"] is not None:
        # Expected for poor spectra; the raised ApiException reports it
        runtime.logger.info(calibration_data["error"])
        raise ApiException(
            f"m/z fitting for sample '{sample.sample_item_name}' failed: "
            f"{calibration_data['error']}",
            tech_message,
            422,
        )
    elif calibration_data["warning"] is not None:
        raise_api_warning(
            f"m/z fitting sample '{sample.sample_item_name}' warning: "
            f"{calibration_data['warning']}",
            tech_message,
        )

    return {
        "data": calibration_data,
        "message": f"Finished to m/z fit sample '{sample.sample_item_name}'.",
        "_notification_data": {
            **calibration_data,
            **notification_data,
        },
    }


async def _release_apply_hold(
    held_batch_ids: list[str],
    pending_recalibration_ids: list[str],
    run: str,
) -> None:
    """Release the ``processing`` hold of a calibration run that raised.

    The run is a file's apply (:func:`calibration_mz_apply`) or a batch
    **Recalibrate** (:func:`calibration_mz_calibrate_batch`); ``run`` names
    it in the log. Each batch the run held goes back to what it waited on: a
    pending ``recalibrate`` to ``recalibrate``, any other to ``rematch``,
    since the run may have rewritten a file's axis and removed its matches
    before it raised. The writes go only over ``processing``: a status
    written over the hold while the run went on (a ``recalibrate`` included)
    asked for work after it, so it stays.

    A batch held by another run before this one started is not in
    ``held_batch_ids``; that run releases it. A failure here is logged and
    swallowed, so the caller re-raises the run's own error.
    """
    try:
        if pending_recalibration_ids:
            await update_sample_batch_status(
                sample_batch_ids=pending_recalibration_ids,
                status="recalibrate",
                independent_transaction=True,
                only_over=["processing"],
            )
        # After the write above, which takes the pending batches off
        # "processing", so this one passes them by.
        await update_sample_batch_status(
            sample_batch_ids=held_batch_ids,
            status="rematch",
            independent_transaction=True,
            only_over=["processing"],
        )
    except Exception as e:
        # The batches keep "processing" until the startup reset; the run's
        # own error is the one the caller reports.
        runtime.logger.error(f"Could not release the batches of the failed {run}: {e}")
    else:
        runtime.logger.info(
            f"Released {len(held_batch_ids)} batch(es) held by the failed {run}"
        )


def _claimed_ids(claim_result: dict) -> list[str]:
    """The batches a claim's ``processing`` write changed, so took."""
    return claim_result["data"]["updated_batch_ids"]


async def _release_apply_claim(
    claim: asyncio.Future,
    read_free_ids: list[str],
    pending_recalibration_ids: list[str],
    run: str,
) -> None:
    """Release the batches a file's apply took, once its claim has ended.

    Waits for the claim when the apply was cancelled while it was under way:
    the claim is shielded, so it ends either way. A batch the claim did not
    change was held by another run, whose hold stays. A claim that raised
    may have committed before it did (its select and its emit come after),
    so every batch read free (``read_free_ids``) is released as a taken one:
    the release writes only over "processing". Of the batches that waited
    on a recalibration, only those taken go back to "recalibrate".
    """
    try:
        held = _claimed_ids(await claim)
    except Exception:
        held = read_free_ids
    await _release_apply_hold(
        held_batch_ids=held,
        pending_recalibration_ids=[i for i in pending_recalibration_ids if i in held],
        run=run,
    )


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    success_reload=[("match", "affected_sample_batch_ids")],
    error_notification_rooms=["user_id"],
    error_reload=[("match", "affected_sample_batch_ids")],
)
async def calibration_mz_apply(
    fit: dict,
    filename: str,
    manual: bool = False,
    accept_quality_issues: bool = False,
    transferred: bool = False,
    held_sample_batch_id: str | None = None,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id=None,
    parent_id=None,
) -> dict:
    """
    Apply m/z calibration to a sample file.
    Steps:
    - Retrieve sample file
    - Get affected sample items and their batches
    - Set non-ACQUISITION batches to "processing", but the one the caller
      holds (``held_sample_batch_id``); the apply holds the batches this
      write changed, not those it read free
    - Prepare progress user notification
    - Apply m/z calibration
    - Judge the fit against the quality bar (see :func:`stamp_quality_verdict`)
    - Stamp when it was fitted (``fitted_at``) and, for a TOF file, what it
      keeps of the acquisition axis (:func:`.lib.acquisition_axis.resolve`,
      read before the apply)
    - Update sample file database record with new calibration
    - Notify completion for each affected batch and remove existing matches
    - Set non-ACQUISITION batches to "rematch", keeping a pending
      "recalibrate" (one held before the apply or set while it ran), but
      the one the caller holds
    - On any error from the "processing" write on, a cancel included,
      release the batches that write took (:func:`_release_apply_claim`,
      shielded) and re-raise
    - Return m/z fit result data and message

    :param fit: Fit dictionary.
    :param filename: Name of the sample file.
    :param manual: Whether an operator asked for this calibration rather than
        the automatic pipeline. Governs the acquisition-drift marker only -
        see :func:`carry_acquisition_drift`.
    :param accept_quality_issues: Whether an operator accepted this fit
        knowing it misses the quality bar; stores it ``verified`` anyway.
    :param transferred: Whether ``fit`` is a calibration transferred from
        neighbouring files (:func:`calibration_mz_transfer`) rather than a fit
        of this file. It is stored as it comes, ``status: "transferred"``: it
        has no quality block to judge, and no pre-fit error a drift marker
        could be read from.
    :param held_sample_batch_id: The batch the caller holds at
        ``processing`` while it applies this file among others (a batch
        Recalibrate, :func:`calibration_mz_calibrate_batch`). The apply
        leaves that batch's status alone, so the hold lasts until the caller
        ends it; it still removes the matches of the batch's samples. Every
        other batch is written as without it: one another run holds at
        ``processing`` (a rematch) still ends at ``rematch``. None, the
        default, holds no batch.
    :param independent_transaction: Whether to run as independent transaction
    :param user_id: Current user triggered operation (for user notifications)
    :param process_id: Process ID for tracking
    :param parent_id: Parent process ID for tracking
    :return: Dictionary containing fit results and notification data
    """
    # --- Retrieve sample file ---
    sample_file = await fetch_sample_file(filename=filename)

    # --- Get affected sample items and their batches ---
    affected = await fetch_affected_sample_data(
        sample_file_ids=[sample_file.sample_file_id], include_objects=True
    )
    affected_sample_item_ids = affected.affected_sample_item_ids
    affected_sample_batch_ids = affected.affected_sample_batch_ids
    affected_samples = cast(list[Sample], affected.affected_samples)
    affected_sample_batches = cast(list[SampleBatch], affected.affected_sample_batches)

    # --- Set non-ACQUISITION batches to "processing" ---
    # The batches whose status this apply writes. Not the batch the caller
    # holds: its run set "processing" and ends it, and a "rematch" written
    # here would release it after the first file, while the run still
    # re-fits the others.
    status_batches = [
        b
        for b in affected_sample_batches
        if b.sample_batch_type != "ACQUISITION"
        and b.sample_batch_id != held_sample_batch_id
    ]
    non_acquisition_batch_ids = [b.sample_batch_id for b in status_batches]
    # Read before the "processing" write below covers it: the batches that
    # wait on a recalibration still wait on it after this apply (see the
    # write at the end). Only the batches this apply writes: an ACQUISITION
    # batch is never held, so a run on it may change its status meanwhile,
    # and a restore would write over that.
    pending_recalibration_ids = [
        b.sample_batch_id for b in status_batches if b.status == "recalibrate"
    ]
    # The batches read free: one already at "processing" is held by another
    # run (a forced rematch, a batch Recalibrate of another batch that shares
    # this file), which releases it itself. What this apply holds is decided
    # by its write below, not by this read: another apply may take one of
    # these batches between the two.
    read_free_ids = [
        b.sample_batch_id for b in status_batches if b.status != "processing"
    ]
    # The claim is one write of "processing", which changes only the batches
    # not at "processing" already; the batches it changed are the ones this
    # apply holds. Two applies that both read a batch free cannot both count
    # it: the one whose write changed no row leaves it to the other. The
    # claim runs as a task of its own, shielded, so a cancel while it is
    # under way still learns what it took (``_release_apply_claim``).
    claim = asyncio.ensure_future(
        update_sample_batch_status(
            sample_batch_ids=non_acquisition_batch_ids,
            status="processing",
            independent_transaction=True,
        )
    )

    try:
        held_batch_ids = _claimed_ids(await asyncio.shield(claim))
        runtime.logger.info(
            f"Set {len(held_batch_ids)} of {len(non_acquisition_batch_ids)} "
            "non-ACQUISITION batch(es) to 'processing' for calibration apply"
        )

        # --- Prepare progress user notification. ---
        total_samples = len(affected_sample_item_ids)
        notification = UserNotification(
            process_id=process_id or gen_id(8),
            parent_id=parent_id,
            type="calibration_mz_apply",
            status="pending",
            message=(
                f"Applying m/z fit for sample file '{filename}'. "
                f"Samples affected: {total_samples}."
            ),
            data={
                "sample_item_ids": affected_sample_item_ids,
                "filename": filename,
                "_room_ids": [sample_file.sample_file_id],
                "_user_id": user_id,
            },
        )

        await send_progress_user_notification(notification, 0.1)

        # Before the apply, which trims the parameters the seal covers.
        sealed = fit_seal_valid(fit, filename)
        # Before the apply too: a file still on its acquisition axis gives the
        # index that axis starts at only until the apply rewrites it.
        acquisition = (
            await asyncio.to_thread(
                acquisition_axis.resolve,
                filename,
                sample_file.mz_calibration,
                fit,
                not previous_fit_moved_the_axis(sample_file.mz_calibration),
            )
            if _is_tof(filename)
            else None
        )

        # --- Apply m/z calibration to file ---
        calibration_handler = get_calibration_handler(
            filename=filename, calibration_params=None, notification=notification
        )
        await calibration_handler.apply(fit)
        updated_mz_axis = (await asyncio.to_thread(get_sum_signal, filename)).mz.values
        new_mz_range = [updated_mz_axis[0], updated_mz_axis[-1]]

        issues = (
            []
            if transferred
            else stamp_quality_verdict(
                fit,
                filename,
                accept=accept_quality_issues,
                accepted_by=user_id,
                sealed=sealed,
            )
        )
        if issues:
            # INFO: a data condition the record and the badge carry.
            consequence = (
                "accepted by an operator"
                if fit.get("accepted_by") is not None
                else "kept out of matching"
                if not fit["verified"]
                else "matched anyway (quality gate: warn)"
            )
            runtime.logger.info(
                f"m/z calibration of '{filename}' applied below the quality bar, "
                f"{consequence}: " + " ".join(issue["message"] for issue in issues)
            )
        acquisition_axis.stamp(fit, acquisition)
        if carry_acquisition_drift(
            fit,
            sample_file.mz_calibration,
            filename,
            manual=manual,
            cleared_by=user_id,
        ):
            await clear_drift_suppression(sample_file.instrument)

        await send_progress_user_notification(notification, 0.3)

        # --- Update sample file database record with new calibration ---
        sample_file.mz_calibration = fit
        sample_file.range = new_mz_range
        await update_sample_file(
            sample_file.sample_file_id, SampleFileUpdate(**sample_file.to_dict())
        )

        await send_progress_user_notification(notification, 0.8)

        # --- Per-batch: notify and remove existing matches ---
        for sample_batch in affected_sample_batches:
            sample_batch_id = sample_batch.sample_batch_id
            sample_batch_name = sample_batch.sample_batch_name
            batch_samples = [
                sample
                for sample in affected_samples
                if sample.sample_batch_id == sample_batch_id
            ]

            batch_notification = UserNotification(
                process_id=gen_id(8),
                parent_id=process_id,
                type="calibration_mz_apply",
                status="pending",
                message=(
                    f"Applied m/z fit to '{filename}'. "
                    f"Affected samples in batch '{sample_batch_name}': "
                    f"{len(batch_samples)}."
                ),
                data={
                    "sample_batch_id": sample_batch_id,
                    "_room_ids": [sample_batch_id],
                    "_user_id": user_id,
                },
            )
            await send_progress_user_notification(batch_notification)

            # FAQ_match removes matches in all samples associated with filename
            for sample_item in batch_samples:
                await match_remove_sample(
                    sample_item_id=sample_item.sample_item_id,
                    full_remove=True,
                    independent_transaction=False,
                    user_id=user_id,
                    process_id=gen_id(8),
                    parent_id=process_id,
                )
        # --- Set non-ACQUISITION batches to "rematch" ---
        # ACQUISITION batches being matched for the first time.
        # A batch that waited on a recalibration goes back to "recalibrate": this
        # apply re-fits one file, and the batch's other files still owe the
        # recalibration (a recalibration ends in a rematch, so it covers this
        # one). The rematch write passes never_lower, so a "recalibrate" written
        # over "processing" while this apply ran - by a rematch forced from
        # "recalibrate" finishing - is kept too.
        if pending_recalibration_ids:
            await update_sample_batch_status(
                sample_batch_ids=pending_recalibration_ids,
                status="recalibrate",
                independent_transaction=True,
            )
        await update_sample_batch_status(
            sample_batch_ids=non_acquisition_batch_ids,
            status="rematch",
            independent_transaction=True,
            never_lower=True,
        )
        runtime.logger.info(
            f"Set {len(non_acquisition_batch_ids)} non-ACQUISITION batch(es) "
            "to 'rematch' after applying m/z calibration"
        )
    except BaseException:
        # Shielded: a background task runs inside the http middlewares' anyio
        # task group, whose cancellation is level-triggered, so an unshielded
        # release of a cancelled apply would be cancelled in turn and leave
        # the batches at "processing".
        await asyncio.shield(
            _release_apply_claim(
                claim,
                read_free_ids=read_free_ids,
                pending_recalibration_ids=pending_recalibration_ids,
                run=f"m/z calibration apply of '{filename}'",
            )
        )
        raise

    # --- Return m/z fit result data and message ---
    message = (
        f"Applied m/z fit to '{filename}'. Number of affected samples: {total_samples}."
    )
    runtime.logger.info(message)
    reasons = " ".join(issue["message"] for issue in issues)
    if not fit["verified"]:
        message += (
            " The fit does not meet the calibration quality bar, so its samples "
            f"are excluded from matching and peak assignment: {reasons}"
        )
    elif issues and fit.get("accepted_by") is None:
        message += (
            " The fit does not meet the calibration quality bar; matching and "
            f"peak assignment use it regardless: {reasons}"
        )
    return {
        # Applied below the bar and not accepted: announced as a warning.
        "status": (
            "partial" if issues and fit.get("accepted_by") is None else "success"
        ),
        "data": {
            "fit": fit,
        },
        "message": message,
        "_notification_data": {
            "affected_sample_item_ids": affected_sample_item_ids,
            "affected_sample_batch_ids": affected_sample_batch_ids,
            "filename": filename,
            "sample_file_id": sample_file.sample_file_id,
        },
    }


#: A caller's last word on a fit before :func:`calibration_mz_calibrate_sample`
#: applies it: given the fit, sealed and with its quality block and the
#: preview of its verdict, it answers whether to apply it. The TOF
#: re-calibration runner (``recalibrate_tof``) turns down a fit below the bar
#: that would replace one that cleared it, and records what the file had
#: before one it lets through.
BeforeApply = Callable[[dict], Awaitable[bool]]


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    success_reload=[("match", "affected_sample_batch_ids")],
    error_notification_rooms=["user_id"],
    error_reload=[("match", "affected_sample_batch_ids")],
)
async def calibration_mz_calibrate_sample(
    sample_item_id: str,
    mz_calibration_params: MzCalibrationParams,
    manual: bool = False,
    before_apply: BeforeApply | None = None,
    held_sample_batch_id: str | None = None,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
):
    """
    Performs m/z calibration on a single sample using specified calibration parameters.

    Steps:
    - Retrieve sample and affected sample/batch IDs
    - Fit m/z calibration parameters
    - Ask ``before_apply``, when given, whether to apply the fit
    - Apply calibration to the sample file
    - Return notification data for reload events

    :param sample_item_id: The ID of the sample to be calibrated
    :type sample_item_id: str
    :param mz_calibration_params: The calibration parameters to be used
    :type mz_calibration_params: MzCalibrationParams
    :param manual: Whether an operator asked for this calibration rather than
        the automatic pipeline; forwarded to :func:`calibration_mz_apply`.
    :type manual: bool
    :param before_apply: The caller's last word on the fit (:data:`BeforeApply`):
        given the fit as it is about to be applied, it answers whether to
        apply it. A fit it turns down is not applied, and nothing of the
        file changes: the answer then says ``withheld``. None applies every
        fit, as the pipeline and the dialog do.
    :type before_apply: BeforeApply | None
    :param held_sample_batch_id: The batch the caller holds at
        ``processing``; forwarded to :func:`calibration_mz_apply`, which
        leaves its status alone. None holds no batch.
    :type held_sample_batch_id: str | None
    :param independent_transaction: Whether to run as independent transaction
    :type independent_transaction: bool
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for tracking
    :type process_id: str | None, optional
    :param parent_id: Parent process ID for tracking
    :type parent_id: str | None, optional
    :raises NotFoundException: If sample not found.
    :raises ValueError: If the sample does not have a valid filename associated with it.
    :raises ApiException: For any exceptions that occur during the calibration process.
    """
    # --- Retrieve sample and affected IDs ---
    # Calibrated under the current version of its ionization mode, whose
    # calibration collection an edit may have changed, and recorded under it.
    await move_to_current_versions(sample_item_ids=[sample_item_id])
    sample = await fetch_sample(sample_item_id)
    (
        affected_sample_item_ids,
        affected_sample_batch_ids,
        *_,
    ) = await fetch_affected_sample_data(sample_file_ids=[sample.sample_file_id])

    runtime.logger.info(f"...m/z calibrating sample '{sample.sample_item_name}' ...")

    # --- Prepare progress notification ---
    notification = UserNotification(
        process_id=process_id or gen_id(8),
        parent_id=parent_id,
        type="calibration_mz_calibrate_sample",
        status="pending",
        message=f"m/z calibrating sample '{sample.sample_item_name}'.",
        data={
            "sample_item_id": sample_item_id,
            "filename": sample.filename,
            "_room_ids": _user_rooms(user_id),
            "_user_id": user_id,
        },
    )
    await send_progress_user_notification(notification, 0.1)

    # --- Perform m/z fit ---
    # Errors/warnings raise ApiException with _notification_data
    calibration_mz_fit_result = await calibration_mz_fit(
        sample_item_id=sample_item_id,
        mz_calibration_params=mz_calibration_params,
        independent_transaction=False,
        user_id=user_id,
        process_id=gen_id(8),
        parent_id=process_id,
    )
    fit = calibration_mz_fit_result["data"].get("fit", None)
    await send_progress_user_notification(notification, 0.3)

    # --- The caller's last word on it ---
    if before_apply is not None and fit is not None and not await before_apply(fit):
        runtime.logger.info(
            f"m/z fit of sample '{sample.sample_item_name}' withheld by its "
            "caller: not applied."
        )
        return {
            "status": "success",
            "message": (
                f"Sample '{sample.sample_item_name}' m/z fitted; the fit was "
                "withheld and not applied."
            ),
            "data": {"withheld": True},
            "_notification_data": {
                "sample_item_id": sample_item_id,
                "sample_file_id": sample.sample_file_id,
                "filename": sample.filename,
                "affected_sample_item_ids": affected_sample_item_ids,
                "affected_sample_batch_ids": affected_sample_batch_ids,
            },
        }

    # --- Apply m/z calibration ---
    await calibration_mz_apply(
        fit=fit,
        filename=sample.filename,
        manual=manual,
        held_sample_batch_id=held_sample_batch_id,
        independent_transaction=False,
        user_id=user_id,
        process_id=gen_id(8),
        parent_id=process_id,
    )
    # Whether this fit's pre-calibration error can be attributed to the
    # acquisition axis at all is decided in ``carry_acquisition_drift``, which
    # records the verdict on ``fit``. A manual recalibration measures its error
    # on the axis the fit it overrules already moved, so telling the operator
    # to retune the instrument over it - and burning the once-a-day warning
    # slot on it - would blame the instrument for the previous fit.
    if fit and fit.get("acquisition_drift"):
        await warn_on_acquisition_drift(fit, sample.instrument, sample.filename)
    await send_progress_user_notification(notification, 0.95)

    # ``fit`` carries the verdict ``calibration_mz_apply`` stamped on it; the
    # callers use it to keep a below-bar file out of matching.
    verified = bool(fit and fit.get("verified"))
    quality_issues = (fit or {}).get("quality_issues") or []
    message = f"Sample '{sample.sample_item_name}' m/z calibrated."
    if not verified:
        message = (
            f"Sample '{sample.sample_item_name}' m/z calibrated below the quality "
            "bar and excluded from matching: "
            + " ".join(issue["message"] for issue in quality_issues)
        )
    return {
        "status": "success" if verified else "partial",
        "message": message,
        "data": {
            "verified": verified,
            "quality_issues": quality_issues,
            # The mode the fit was made in: the sample's, moved onto its
            # current version above. A batch Recalibrate reads it to tell
            # which other batches' samples this fit covers.
            "ionization_mode_id": sample.ionization_mode_id,
        },
        "_notification_data": {
            "sample_item_id": sample_item_id,
            "sample_file_id": sample.sample_file_id,
            "filename": sample.filename,
            "affected_sample_item_ids": affected_sample_item_ids,
            "affected_sample_batch_ids": affected_sample_batch_ids,
        },
    }


@dataclass(frozen=True)
class TransferOutcome:
    """What :func:`calibration_mz_transfer` did for a file."""

    #: Whether a transferred calibration was applied.
    applied: bool
    #: The record applied; None when none was.
    record: dict | None = None
    #: Why none was, as a clause; None when one was.
    reason: str | None = None


def transfer_replaces(record: dict | None) -> str | None:
    """Why a transfer may not replace a file's record, or None when it may.

    A transfer replaces the converter's record (:func:`is_unfitted_record`)
    and an earlier transfer. It never replaces a fit of the file itself: that
    wins over a transfer. Nor a failed fit's marker, which MAS-178 left out
    of its scope; nor no record at all.
    """
    if is_unfitted_record(record) or is_transferred_record(record):
        return None
    if isinstance(record, dict) and record.get("status") == "failed":
        return (
            "its own m/z calibration failed, and a transfer does not stand "
            "in for a failed fit"
        )
    if record is None:
        return "it has no calibration record to transfer one over"
    return "it holds a fit of its own, which a transfer does not replace"


async def calibration_mz_transfer(
    sample_file_id: str,
    user_id: int | None = None,
    process_id: str | None = None,
) -> TransferOutcome:
    """
    Give a TOF file in a mode without calibrants its neighbours' calibration.

    The parameters of the nearest fitted files of the same instrument and
    polarity, interpolated in time within
    :data:`calibration_config.TOF_TRANSFER_WINDOW_S`
    (``tof_calibration_transfer`` says how), applied as any fit is
    (:func:`calibration_mz_apply`): the file's axes are recomputed from its
    TOF index, its matches removed and its analysis batches flagged
    ``rematch``. The record says ``status: "transferred"`` and names its
    sources and the time gap.

    :param sample_file_id: The file.
    :param user_id: Current user triggered operation (for user notifications)
    :param process_id: Parent process ID for tracking
    :return: Whether a transfer was applied, the record, or why not.
    """
    async with async_session() as session:
        sample_file = await session.get(SampleFile, sample_file_id)
    if sample_file is None:
        return TransferOutcome(False, reason="the file is gone")
    refused = transfer_replaces(sample_file.mz_calibration)
    if refused is not None:
        return TransferOutcome(False, reason=refused)
    plan = await plan_transfer(sample_file)
    if plan.record is None:
        return TransferOutcome(False, reason=plan.reason)
    record = plan.record
    await calibration_mz_apply(
        fit=record,
        filename=sample_file.filename,
        transferred=True,
        independent_transaction=False,
        user_id=user_id,
        process_id=gen_id(8),
        parent_id=process_id,
    )
    transfer = record["transfer"]
    runtime.logger.info(
        f"Transferred an m/z calibration to '{sample_file.filename}' from "
        f"{len(transfer['sources'])} neighbouring file(s), the nearest "
        f"{transfer['gap_s']:.0f} s away."
    )
    return TransferOutcome(True, record=record)


# How many failed samples the batch calibration warning names one by one
# before it reports the rest as a count. The message is the only part of the
# failure that reaches the user - the notification pane renders type, status
# and message, and nothing consumes the per-sample detail carried in the
# payload - so it has to name them, without letting a large batch turn one
# notification into a wall of text. The payload carries the records the
# message names and no more: a notification is published to every backend
# process through Redis pub/sub, and a record per sample would make it the
# size of the batch.
MAX_LISTED_CALIBRATION_FAILURES = 10


def _compose_calibration_failure_message(
    failed_sample_items: list[dict],
    header: str = "Failed to calibrate {n} sample(s).",
) -> str:
    """
    Summarise a batch calibration's failures, naming the samples.

    Same shape as the aggregate ``re_process_sample_files`` builds for its own
    partial failures: a count, then one line per failure giving the sample and
    the reason, truncated to ``MAX_LISTED_CALIBRATION_FAILURES`` entries.

    :param failed_sample_items: Per-sample failure records collected by
        :func:`calibration_mz_calibrate_samples`.
    :type failed_sample_items: list[dict]
    :param header: First line, with ``{n}`` for the number of samples.
    :type header: str
    :return: Warning message naming the samples that were not calibrated.
    :rtype: str
    """
    listed = failed_sample_items[:MAX_LISTED_CALIBRATION_FAILURES]
    lines = [
        f"{failed['sample_item']['sample_item_name']}: {failed['warning_message']}"
        for failed in listed
    ]
    remaining = len(failed_sample_items) - len(listed)
    if remaining:
        lines.append(f"...and {remaining} more.")
    return "\n".join([header.format(n=len(failed_sample_items))] + lines)


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    success_reload=[("match", "affected_sample_batch_ids")],
    error_notification_rooms=["user_id"],
    error_reload=[("match", "affected_sample_batch_ids")],
)
async def calibration_mz_calibrate_samples(
    sample_item_ids: list[str],
    mz_calibration_params: MzCalibrationParams,
    manual: bool = False,
    held_sample_batch_id: str | None = None,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """
    Perform m/z calibration on a list of samples using specified calibration parameters.

    Steps:
    - Emit progress notification for the batch
    - Calibrate each sample, collecting affected IDs
    - On per-sample failure, log warning and continue
    - Fetch affected batch IDs from all touched sample IDs
    - Raise a warning naming the samples that failed or were calibrated
      below the quality bar - the first ``MAX_LISTED_CALIBRATION_FAILURES``
      of each - and counting the rest
    - Return calibration summary and notification data

    On success (in ``data``) and in the warning's payload, the files it
    re-fitted, each under the mode it was fitted in
    (``recalibration_done.REFITTED_FILES_KEY``): a file fitted below the
    quality bar was re-fitted, one whose fit failed was not. A file fitted
    twice, through two samples in two modes, keeps the later fit, so it is
    listed under that mode alone.

    :param sample_item_ids: List of sample item IDs to be calibrated.
    :type sample_item_ids: Iterable[str]
    :param mz_calibration_params: Calibration parameters to be used.
    :type mz_calibration_params: MzCalibrationParams
    :param manual: Whether an operator asked for this calibration rather than
        the automatic pipeline; forwarded per sample.
    :type manual: bool
    :param held_sample_batch_id: The batch the caller holds at
        ``processing``; forwarded per sample, so no apply releases it.
        None holds no batch.
    :type held_sample_batch_id: str | None
    :param independent_transaction: Whether to run as independent transaction.
    :type independent_transaction: bool
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process ID for operations tracking.
    :type process_id: str | None, optional
    :param parent_id: Parent process ID for operations tracking.
    :type parent_id: str | None, optional
    :raises NotFoundException: If any sample not found.
    :raises ApiException: If calibration fails.
    :return: A dictionary of calibration results for each sample in the batch.
    :rtype: dict
    """
    runtime.logger.info(f"...m/z calibrating {len(sample_item_ids)} samples ...")

    # --- Prepare progress user notification ---
    notification = UserNotification(
        process_id=process_id or gen_id(8),
        parent_id=parent_id,
        type="calibration_mz_calibrate_samples",
        status="pending",
        message=f"m/z calibrating {len(sample_item_ids)} samples.",
        # The count is in the message; the ids would make the packet the size
        # of the batch.
        data={"_user_id": user_id},
    )
    await send_progress_user_notification(notification)

    # --- Calibrate each sample and collect all affected IDs ---
    affected_sample_item_ids = set()
    failed_sample_items = []
    below_bar_sample_items = []
    # Each re-fitted file, and the mode of its last fit: a later fit of the
    # file replaces the record of an earlier one.
    fitted: dict[str, str] = {}

    for sample_item_id in sample_item_ids:
        # Wrap in try/except to not break the loop if one item fails
        try:
            # Calibrate sample using specified parameters
            calibration_result = await calibration_mz_calibrate_sample(
                sample_item_id=sample_item_id,
                mz_calibration_params=mz_calibration_params,
                manual=manual,
                held_sample_batch_id=held_sample_batch_id,
                independent_transaction=False,
                user_id=user_id,
                process_id=gen_id(8),
                parent_id=process_id,
            )
            result_data = calibration_result.get("data") or {}
            sample_file_id = (calibration_result.get("_notification_data") or {}).get(
                "sample_file_id"
            )
            if sample_file_id and result_data.get("ionization_mode_id"):
                fitted[sample_file_id] = result_data["ionization_mode_id"]
            if not result_data.get("verified", True):
                sample = await fetch_sample(sample_item_id=sample_item_id)
                below_bar_sample_items.append(
                    {
                        "sample_item": {
                            "sample_item_id": sample.sample_item_id,
                            "sample_item_name": sample.sample_item_name,
                            "filename": sample.filename,
                        },
                        "warning_message": " ".join(
                            issue["message"]
                            for issue in result_data.get("quality_issues") or []
                        ),
                    }
                )
            # Collect affected items from successful calibration
            affected_sample_item_ids.update(
                calibration_result.get("_notification_data", {}).get(
                    "affected_sample_item_ids", []
                )
            )
        except ApiException as e:
            sample = await fetch_sample(sample_item_id=sample_item_id)

            # INFO per sample: the failures are aggregated into the batch
            # result and shown to the user.
            runtime.logger.info(
                f"Calibrating sample '{sample.sample_item_name}' "
                f"failed: {e.user_message}"
            )
            failed_sample_items.append(
                {
                    "sample_item": {
                        "sample_item_id": sample.sample_item_id,
                        "sample_item_name": sample.sample_item_name,
                        "filename": sample.filename,
                    },
                    "warning_message": e.user_message,
                }
            )
            # Collect affected items from failed calibration
            affected_sample_item_ids.update(
                e.tech_message.get("_notification_data", {}).get(
                    "affected_sample_item_ids", []
                )
            )

    # --- Resolve affected batch IDs ---
    if affected_sample_item_ids:
        _, affected_sample_batch_ids, *_ = await fetch_affected_sample_data(
            sample_item_ids=list(affected_sample_item_ids)
        )
    else:
        affected_sample_batch_ids = []

    # --- Raise warning if any samples failed or calibrated below the bar ---
    if failed_sample_items or below_bar_sample_items:
        warning_message = "\n".join(
            _compose_calibration_failure_message(items, header)
            for items, header in (
                (failed_sample_items, "Failed to calibrate {n} sample(s)."),
                (
                    below_bar_sample_items,
                    "{n} sample(s) calibrated below the quality bar and "
                    "excluded from matching.",
                ),
            )
            if items
        )
        # The records the message names, with the counts behind them; the
        # batches are what the reloads are addressed to.
        raise_api_warning(
            warning_message,
            {
                "summary": {
                    "failed": len(failed_sample_items),
                    "below_bar": len(below_bar_sample_items),
                    "total": len(sample_item_ids),
                },
                "samples_calibrate_failed": failed_sample_items[
                    :MAX_LISTED_CALIBRATION_FAILURES
                ],
                "samples_calibrated_below_bar": below_bar_sample_items[
                    :MAX_LISTED_CALIBRATION_FAILURES
                ],
                # Not the count above: the batch Recalibrate reads which
                # files, to tell which batches owe no recalibration.
                REFITTED_FILES_KEY: refitted_files(fitted),
                "_notification_data": {
                    "affected_sample_batch_ids": affected_sample_batch_ids,
                },
            },
        )

    # No sample ids: the batches are what the reloads are addressed to, and
    # the count is in the message.
    return {
        "message": (
            f"M/z calibrated {len(sample_item_ids)} samples. "
            f"Number of batches affected: {len(affected_sample_batch_ids)}."
        ),
        # Outside the notification data, which a success's packet carries.
        "data": {REFITTED_FILES_KEY: refitted_files(fitted)},
        "_notification_data": {
            "affected_sample_batch_ids": affected_sample_batch_ids,
        },
    }


async def _lower_done_batches(
    sample_batch_id: str,
    affected_sample_batch_ids: list[str],
    fitted: dict[str, str],
    started_versions: dict[str, dict | None],
) -> None:
    """Lower the other batches a batch **Recalibrate** did the recalibration of.

    Each other affected batch at ``recalibrate`` whose every sample the run
    re-fitted, on the collection its mode offers now
    (:func:`.lib.recalibration_done.recalibration_done`), goes to
    ``rematch``, written only over ``recalibrate``. Any other keeps its
    status: a batch with a file the run did not fit still owes the
    recalibration for it.
    """
    others = [
        i for i in dict.fromkeys(affected_sample_batch_ids) if i != sample_batch_id
    ]
    if not others or not fitted:
        return
    async with async_session() as session:
        pending = (
            (
                await session.execute(
                    select(SampleBatch.sample_batch_id).where(
                        SampleBatch.sample_batch_id.in_(others),
                        SampleBatch.status == "recalibrate",
                    )
                )
            )
            .scalars()
            .all()
        )
    done = await recalibration_done(pending, fitted, started_versions)
    if not done:
        return
    # Only over "recalibrate": a batch another run took since the read keeps
    # that run's hold.
    lowered = await update_sample_batch_status(
        sample_batch_ids=sorted(done),
        status="rematch",
        independent_transaction=True,
        only_over=["recalibrate"],
    )
    runtime.logger.info(
        f"Set {len(lowered['data']['updated_batch_ids'])} other batch(es) from "
        "'recalibrate' to 'rematch': the run re-fitted every file they hold"
    )


# The statuses a batch **Recalibrate** may claim its batch from: any but
# "processing", which another run holds.
_BATCH_CLAIMABLE = [
    status
    for status in sample_batch_config.SAMPLE_BATCH_STATUSES
    if status != "processing"
]


def _claimed(claim_result: dict) -> bool:
    """Whether a batch claim's conditional write took the batch."""
    return claim_result["data"]["updated_batches"] > 0


def _locked(sample_batch_id: str, sample_batch_name: str) -> dict:
    """The answer of a batch **Recalibrate** whose batch another run holds."""
    message = (
        f"Sample batch '{sample_batch_name}' "
        "is currently being processed - calibration is locked."
    )
    # Routine concurrency outcome, reported to the user via the response
    runtime.logger.info(message)
    return {
        "status": "locked",
        "message": message,
        "_notification_data": {"affected_sample_batch_ids": [sample_batch_id]},
    }


async def _release_batch_claim(
    claim: asyncio.Future,
    sample_batch_id: str,
    pending_recalibration: bool,
    run: str,
) -> None:
    """Release a batch **Recalibrate**'s hold, if its claim took the batch.

    Waits for the claim when the run was cancelled while it was under way:
    the claim is shielded, so it ends either way. A claim that changed no row
    lost the batch to another run, whose hold stays. One that raised may have
    committed before it did (its select and its emit come after), so the
    batch is released as a taken one: the release writes only over
    "processing".
    """
    try:
        taken = _claimed(await claim)
    except Exception:
        taken = True
    if taken:
        await _release_apply_hold(
            held_batch_ids=[sample_batch_id],
            pending_recalibration_ids=[sample_batch_id]
            if pending_recalibration
            else [],
            run=run,
        )


@api_controller_background_task(
    success_notification_rooms=["sample_batch_id"],
    success_reload=[("match", "affected_sample_batch_ids")],
    error_notification_rooms=["sample_batch_id"],
    error_reload=[("match", "affected_sample_batch_ids")],
)
async def calibration_mz_calibrate_batch(
    sample_batch_id: str,
    mz_calibration_params: MzCalibrationParams,
    manual: bool = False,
    independent_transaction: bool = False,
    user_id: int | None = None,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """
    Performs m/z calibration on all samples within a given batch
    using specified calibration parameters.

    Steps:
    - Check if sample batch is currently processed (to prevent concurrent calibration).
    - Fetch all samples associated with the specified sample batch.
    - Claim the batch: one write of "processing" over any other status
      (``_BATCH_CLAIMABLE``). When it changes no row, another run claimed the
      batch since the check, and this one answers "locked" as the check does.
    - m/z calibrate each sample in the batch using the provided calibration
      parameters; each file's apply leaves the batch at "processing".
    - Collect and aggregate the results and affected sample/batch IDs.
    - Update the status of affected batches to "rematch" after calibration,
      keeping a pending "recalibrate" the run did not do.
    - Lower each other affected batch at "recalibrate" whose every sample
      the run re-fitted, in the mode it was fitted in and on the collection
      that mode offers now, to "rematch" (:func:`_lower_done_batches`).
    - On an ``ApiException`` from the per-sample work, set the batch to
      "rematch", or keep "recalibrate" when it owed one and the run did not
      re-fit every sample of it as above; lower the other batches the same
      way; and re-raise.
    - On any other error, a cancel included, from the claim to the last
      status write, release the batch (shielded) if the claim took it: back
      to "recalibrate" if it waited on one, else to "rematch", written only
      over "processing", and re-raise.
    - Return the calibration results, including notification data for UI updates.

    :param sample_batch_id: The ID of the sample batch to be calibrated.
    :type sample_batch_id: str
    :param mz_calibration_params: Calibration parameters to be used.
    :type mz_calibration_params: MzCalibrationParams
    :param manual: Whether an operator asked for this calibration rather than
        the automatic pipeline; forwarded per sample.
    :type manual: bool
    :param independent_transaction: Whether to run as independent transaction.
    :type independent_transaction: bool
    :param user_id: Current user triggered operation (for user notifications)
    :type user_id: int | None, optional
    :param process_id: Process identifier for progress tracking
    :type process_id: str | None
    :param parent_id: Parent process identifier
    :type parent_id: str | None
    :raises NotFoundException: If batch or any sample not found.
    :raises ApiException: If calibration fails.
    :return: Calibration results with batch information and notification data
    :rtype: dict
    """
    # --- Retrieve batch and check if it's already processing ---
    sample_batch = await fetch_sample_batch(sample_batch_id)
    sample_batch_name = sample_batch.sample_batch_name

    if sample_batch.status == "processing":
        return _locked(sample_batch_id, sample_batch_name)

    runtime.logger.info(f"Starting m/z calibration for batch '{sample_batch_name}'")

    # --- Fetch samples in the batch ---
    async with async_session() as session:
        result = await session.execute(
            select(Sample).where(Sample.sample_batch_id == sample_batch_id)
        )

        samples = result.scalars().all()
    if not samples:
        raise NotFoundException(f"Sample batch '{sample_batch_name}' has no samples")

    # The claim is one conditional write: two runs that both passed the check
    # above cannot both take the batch. It runs as a task of its own, shielded,
    # so that a cancel while it is under way still learns whether it took the
    # batch: from the claim to the last status write, an error the
    # ApiException branch below has not answered releases the hold
    # (``_release_batch_claim``), but only a hold this run took. Releasing one
    # it lost would write over the winner's "processing".
    claim = asyncio.ensure_future(
        update_sample_batch_status(
            sample_batch_ids=[sample_batch_id],
            status="processing",
            independent_transaction=True,  # reload UI status icons
            only_over=_BATCH_CLAIMABLE,
        )
    )
    released = False
    try:
        if not _claimed(await asyncio.shield(claim)):
            return _locked(sample_batch_id, sample_batch_name)

        # What each mode's collection offers before any file is fitted: a
        # record that names no collection version is judged by whether the
        # mode still offers the same one when the run ends.
        started_versions = await offered_versions(
            {sample.ionization_mode_id for sample in samples}
        )

        # --- Perform calibration on all samples ---
        try:
            calibration_result = await calibration_mz_calibrate_samples(
                sample_item_ids=[sample.sample_item_id for sample in samples],
                mz_calibration_params=mz_calibration_params,
                manual=manual,
                # Each apply leaves this batch at "processing": the writes
                # below end the hold, once every file is re-fitted.
                held_sample_batch_id=sample_batch_id,
                independent_transaction=False,
                user_id=user_id,
                process_id=gen_id(8),
                parent_id=process_id,
            )
        except ApiException as e:
            # The batch goes to rematch, unless it waited on a recalibration
            # that this run did not do for every file: then it still owes it.
            # A run whose samples were all re-fitted, some of them below the
            # quality bar, did the recalibration; the files it re-fitted are
            # in the warning's payload, and any other error names none. The
            # write never lowers a "recalibrate" written over "processing"
            # while the run went on, as the success path's does not.
            tech = e.tech_message if isinstance(e.tech_message, dict) else {}
            fitted = read_refitted_files(tech)
            status = "rematch"
            if sample_batch.status == "recalibrate" and sample_batch_id not in (
                await recalibration_done([sample_batch_id], fitted, started_versions)
            ):
                status = "recalibrate"
            await update_sample_batch_status(
                sample_batch_ids=[sample_batch_id],
                status=status,
                independent_transaction=True,
                never_lower=True,
            )
            released = True
            # The other batches' statuses each apply wrote; those it put back
            # at "recalibrate" may owe it no more.
            await _lower_done_batches(
                sample_batch_id,
                (tech.get("_notification_data") or {}).get(
                    "affected_sample_batch_ids", []
                ),
                fitted,
                started_versions,
            )
            # Re-raise the exception to propagate the error
            raise

        # --- Extract notification data from child operation and prepare response ---
        notification_data = calibration_result.get("_notification_data", {})
        affected_sample_batch_ids = notification_data.get(
            "affected_sample_batch_ids", []
        )

        # --- Update batch statuses ---
        # Every batch with a sample of a re-fitted file goes to rematch, but the
        # write never lowers a "recalibrate": another batch waiting on one still
        # owes it for its other files (the apply put it back at "recalibrate"),
        # and one written over this batch's "processing" while it ran asked for
        # a recalibration after this one. This batch's own pending recalibration
        # is done: its "processing" write covered it.
        await update_sample_batch_status(
            sample_batch_ids=affected_sample_batch_ids,
            status="rematch",
            independent_transaction=True,
            never_lower=True,
        )
        # But one whose every file this run re-fitted owes no more.
        await _lower_done_batches(
            sample_batch_id,
            affected_sample_batch_ids,
            read_refitted_files(calibration_result.get("data")),
            started_versions,
        )
    except BaseException:
        # A cancel, or an error the branch above does not take. Shielded: a
        # background task runs inside the http middlewares' anyio task group,
        # whose cancellation is level-triggered, so an unshielded release of
        # a cancelled run would be cancelled in turn and leave the batch at
        # "processing".
        if not released:
            await asyncio.shield(
                _release_batch_claim(
                    claim,
                    sample_batch_id=sample_batch_id,
                    pending_recalibration=sample_batch.status == "recalibrate",
                    run=f"m/z calibration of batch '{sample_batch_name}'",
                )
            )
        raise

    message = (
        f"Sample batch '{sample_batch_name}' m/z calibrated successfully. "
        f"Affected sample batch count: {len(affected_sample_batch_ids)}. "
    )
    runtime.logger.info(f"{message}Batch status updated to 'rematch'.")

    # --- Return response with notification data ---
    return {
        "status": "success",
        "message": message,
        "_notification_data": {
            "affected_sample_batch_ids": affected_sample_batch_ids,
        },
    }
