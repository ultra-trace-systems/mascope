/**
 * Presentation model for a sample's m/z calibration outcome.
 *
 * The backend persists the outcome in `sample_file.mz_calibration`:
 * - `null` - calibration was never attempted (blank file, or the ionization
 *   mode has no calibration collection); shown as a muted badge so the column
 *   reads as an explicit state, not a missing value. Its tooltip is fixed
 *   product copy and reads wider than that - an attempt that ran and found
 *   nothing to fit against records a `failed` marker rather than leaving this
 *   NULL.
 * - `{status: "failed", ...}` - the automatic pipeline gave up; the sample is
 *   uncalibrated and its matches are skipped until it is recalibrated.
 * - `{status: "unfitted", ...}` - a TOF file still on the m/z axis its
 *   acquisition wrote (the converter's coefficients); never fitted, so its
 *   matches are skipped too. Records registered before the status was stamped
 *   carry neither `status` nor `verified`.
 * - `{status: "poor", quality_issues: [...]}` - a fit was applied but misses
 *   the quality bar. Under the deployment's default `quality_gate: "warn"` it
 *   is still verified and matched; under `"enforce"` it is unverified (matches
 *   skipped) unless an operator accepted it (`verified: true`, `accepted_by`).
 *   Whenever downstream results run on it, the badge keeps saying so.
 * - `{status: "transferred", transfer: {...}}` - a TOF file whose mode has no
 *   calibrants, given the calibration of the nearest fitted files of its
 *   instrument (`@/lib/calibrationTransfer`). Verified and matched; a fit of
 *   the file itself replaces it. A source that extrapolates past its
 *   calibrants leaves an `extrapolated` issue on the record, which the
 *   tooltip says; the badge stays muted, as the record is not judged.
 * - `{status: "ok", verified: true, ...}` - an applied fit that clears the
 *   bar, optionally with a `quality` block (calibration point count, pre/post
 *   mean |m/z error| in ppm) recorded at fit time. `acquisition_drift` marks a
 *   file whose own axis was far off before the fit corrected it: the
 *   calibration is fine, the instrument wants retuning.
 *
 * A stitched sample's record lists its scan ranges in `quality.segments`
 * (`@/lib/calibrationSegments`); the badge of an applied fit names the ranges
 * that were not fitted on calibrants of their own and take a neighbouring
 * range's calibration.
 *
 * A TOF fit's record also says what it was fitted on (`@/lib/calibrationPoints`):
 * every calibrant line it chose from in `quality.points`, the m/z span of the
 * lines it kept in `quality.span`, and the calibration collection's version,
 * the model and the node's version. The badge names the span, and the exponent
 * where the instrument's mass curve is fixed (`@/lib/calibrationCurve`); a
 * record from before these keys, and an Orbitrap one, says what it always did.
 *
 * The sample list says, per sample, whether that collection version is still
 * the one the sample's ionization mode offers a fit
 * (`mz_calibration_collection_stale`): an edit of the calibration
 * collection's compounds, or a mode pointed at another collection, leaves the
 * file fitted on calibrants the mode no longer has. A fit that is otherwise
 * fine then reads `stale` (warn); any other applied fit's tooltip says it too.
 */

import { fixedCurveText } from '@/lib/calibrationCurve'
import { carriedSegmentsText } from '@/lib/calibrationSegments'
import { calibrationSpanText } from '@/lib/calibrationPoints'
import { isTransferred, transferText } from '@/lib/calibrationTransfer'

const ppm = (value) => (value === null || value === undefined ? null : `${value.toFixed(2)} ppm`)

const issueText = (mzCalibration) =>
  (mzCalibration.quality_issues ?? []).map((issue) => issue.message).join(' ')

const driftText = (mzCalibration) => {
  const drift = ppm(mzCalibration.acquisition_drift_ppm)
  return `Acquisition drift${drift ? ` ${drift}` : ''} – consider retuning the instrument.`
}

const STALE_TEXT =
  'Fitted on an older version of the calibration collection: its calibrants ' +
  'have changed since. Recalibrate the batch to fit it on the current ones.'

/**
 * Derive the calibration badge for a sample row.
 *
 * States and their severities, from most to least urgent: `failed` (danger),
 * `poor`, `warned` and `accepted` (warn - a calibration that is not good
 * enough, used or not), `stale` (warn - a fit made on an older version of the
 * calibration collection), `drifted` (info - calibrated fine, the instrument
 * needs attention), `unfitted`/`unverified` (secondary), `transferred` and
 * `ok` (muted), `none`.
 *
 * @param {object|null|undefined} mzCalibration - `sample.mz_calibration` record
 * @param {boolean|null|undefined} [collectionStale] -
 *   `sample.mz_calibration_collection_stale`: true when the fit was made on
 *   another version of the calibration collection than the mode offers now
 * @returns {{state: string, icon: string, severity: string, tooltip: string,
 *   clickable: boolean}} Badge descriptor; `clickable` is false when opening
 *   the calibration dialog cannot help (nothing to calibrate against).
 */
export function calibrationStatus(mzCalibration, collectionStale = null) {
  const status = recordStatus(mzCalibration)
  if (collectionStale !== true) return status
  if (status.state === 'ok' || status.state === 'drifted') {
    return {
      ...status,
      state: 'stale',
      severity: 'warn',
      tooltip: `${status.tooltip.replace(/\.?$/, '.')} ${STALE_TEXT}`
    }
  }
  if (['poor', 'warned', 'accepted', 'unverified'].includes(status.state)) {
    return { ...status, tooltip: `${status.tooltip} ${STALE_TEXT}` }
  }
  return status
}

/** The badge a record gives on its own, without its collection's version. */
function recordStatus(mzCalibration) {
  if (!mzCalibration) {
    return {
      state: 'none',
      icon: 'ph ph-scales',
      severity: 'secondary',
      clickable: false,
      tooltip:
        'No calibration collection defined for the ionization mode, ' +
        'or no matching peaks found.'
    }
  }

  if (mzCalibration.status === 'failed') {
    const attempts = mzCalibration.attempts
      ? ` after ${mzCalibration.attempts} attempt${mzCalibration.attempts === 1 ? '' : 's'}`
      : ''
    const error = mzCalibration.error ? ` (${mzCalibration.error})` : ''
    return {
      state: 'failed',
      icon: 'ph ph-scales',
      severity: 'danger',
      clickable: true,
      tooltip:
        `m/z calibration failed${attempts}${error}. ` +
        'The sample is not calibrated, so matching is skipped. ' +
        'Click to calibrate manually.'
    }
  }

  // Same test as the backend's `is_unfitted_record`.
  const unfitted =
    mzCalibration.status === 'unfitted' ||
    (mzCalibration.status === undefined &&
      mzCalibration.verified === undefined &&
      mzCalibration.quality === undefined &&
      Number.isInteger(mzCalibration.mode) &&
      mzCalibration.par !== undefined)
  if (unfitted) {
    return {
      state: 'unfitted',
      icon: 'ph ph-scales',
      severity: 'secondary',
      clickable: true,
      tooltip:
        'Not calibrated: the m/z axis is as the instrument recorded it. ' +
        'Matching and peak assignment are skipped. Click to calibrate.'
    }
  }

  if (isTransferred(mzCalibration)) {
    return {
      state: 'transferred',
      icon: 'ph ph-scales',
      severity: 'muted',
      clickable: true,
      tooltip:
        `${transferText(mzCalibration)} Its ionization mode has no calibrants of its ` +
        'own. Matches and assignments use it; a fit of the file itself replaces it.'
    }
  }

  const quality = mzCalibration.quality
  const span = calibrationSpanText(mzCalibration)
  const curve = fixedCurveText(mzCalibration)
  const detail = quality
    ? [
        `${quality.n_points} point${quality.n_points === 1 ? '' : 's'}${span ? ` over ${span}` : ''}`,
        quality.pre_fit_mz_error_ppm != null
          ? `${ppm(quality.pre_fit_mz_error_ppm)} → ${
              ppm(quality.post_fit_mz_error_ppm) ?? '?'
            } mean |m/z error|`
          : null,
        curve ? `on ${curve}` : null
      ]
        .filter(Boolean)
        .join(', ')
    : null
  const drift = mzCalibration.acquisition_drift ? ` ${driftText(mzCalibration)}` : ''
  const carried = carriedSegmentsText(mzCalibration)

  if (mzCalibration.status === 'poor') {
    const issues = issueText(mzCalibration)
    if (mzCalibration.verified && mzCalibration.accepted_by == null) {
      // The deployment's quality gate only warns.
      return {
        state: 'warned',
        icon: 'ph ph-scales',
        severity: 'warn',
        clickable: true,
        tooltip:
          `m/z calibration below the quality bar${detail ? ` (${detail})` : ''}: ${issues} ` +
          'Matches and assignments use it – treat their mass errors with care. ' +
          `Click to recalibrate.${carried}${drift}`
      }
    }
    if (mzCalibration.verified) {
      return {
        state: 'accepted',
        icon: 'ph ph-scales',
        severity: 'warn',
        clickable: true,
        tooltip:
          `m/z calibration below the quality bar${detail ? ` (${detail})` : ''}: ${issues} ` +
          'Accepted by a workspace admin, so matches and assignments use it – ' +
          `treat their mass errors with care.${carried}${drift}`
      }
    }
    return {
      state: 'poor',
      icon: 'ph ph-scales',
      severity: 'warn',
      clickable: true,
      tooltip:
        `m/z calibration below the quality bar${detail ? ` (${detail})` : ''}: ${issues} ` +
        'Matching and peak assignment are skipped. ' +
        `Click to recalibrate, or to accept the fit.${carried}${drift}`
    }
  }

  if (!mzCalibration.verified) {
    return {
      state: 'unverified',
      icon: 'ph ph-scales',
      severity: 'secondary',
      clickable: true,
      tooltip:
        'm/z calibration is not verified. Click to calibrate manually.' +
        (detail ? ` (${detail})` : '')
    }
  }

  if (mzCalibration.acquisition_drift) {
    return {
      state: 'drifted',
      icon: 'ph ph-scales',
      severity: 'info',
      clickable: true,
      tooltip:
        `m/z calibrated${detail ? ` (${detail})` : ''}; the calibration corrected the ` +
        `instrument's offset.${carried}${drift}`
    }
  }

  return {
    state: 'ok',
    icon: 'ph ph-scales',
    severity: 'muted',
    clickable: true,
    tooltip: `m/z calibrated${detail ? `: ${detail}` : ''}${carried ? `.${carried}` : ''}`
  }
}
