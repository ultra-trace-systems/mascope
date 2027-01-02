/**
 * A TOF file's m/z calibration transferred from its neighbours.
 *
 * A file whose ionization mode has no calibration collection, on an
 * instrument that alternates it with fitted modes, takes the calibration of
 * the nearest fitted files of the same instrument and polarity: the two on
 * either side interpolated in time, or the one within the window. Its record
 * says `status: "transferred"` and keeps under `transfer` each source's
 * `sample_file_id`, its signed time gap `gap_s` and its `weight`, the gap to
 * the nearest source (`gap_s`) and the window (`window_s`), both in seconds.
 * A fit of the file itself replaces it.
 *
 * A source may be a fit below the quality bar for extrapolating past its
 * calibrants and for nothing else. Each source then also says what it was
 * flagged for (`issues`, the codes, empty for a fit that cleared the bar) and
 * the m/z span of the calibrant lines it kept (`span`), and the record holds
 * one `extrapolated` issue under `quality_issues`, whose message names the
 * sources and their spans: the file's axis outside them is not checked. A
 * record made before sources kept their issues has neither and reads as it
 * always did. A source fitted on its instrument's fixed mass curve names the
 * exponent too (`@/lib/calibrationCurve`), which the transferred calibration
 * then holds.
 */

import { fixedCurveText } from '@/lib/calibrationCurve'

const minutes = (seconds) => {
  const value = Math.round(seconds / 60)
  return `${value} min`
}

/** Whether a record is a transfer from neighbouring files. */
export const isTransferred = (mzCalibration) => mzCalibration?.status === 'transferred'

// What the record carries of its sources: the message of each issue, which
// says that a source extrapolates and on what span
const issuesText = (mzCalibration) =>
  (Array.isArray(mzCalibration.quality_issues) ? mzCalibration.quality_issues : [])
    .map((issue) => issue?.message)
    .filter((message) => typeof message === 'string' && message.length > 0)

/**
 * The sentences that say where a transferred calibration came from, the fixed
 * mass curve it is on where there is one, and what its sources leave unchecked
 * when one extrapolates, or null for any other record.
 *
 * @param {object|null|undefined} mzCalibration - `sample.mz_calibration`
 * @returns {string|null}
 */
export function transferText(mzCalibration) {
  if (!isTransferred(mzCalibration)) return null
  const transfer = mzCalibration.transfer ?? {}
  const sources = transfer.sources ?? []
  const gap = typeof transfer.gap_s === 'number' ? minutes(transfer.gap_s) : null
  const from =
    sources.length === 2
      ? 'm/z calibration transferred from the two nearest fitted files of the ' +
        `instrument, interpolated in time${gap ? ` (the nearer ${gap} away)` : ''}.`
      : 'm/z calibration transferred from the nearest fitted file of the instrument' +
        `${gap ? `, ${gap} away` : ''}.`
  const curve = fixedCurveText(mzCalibration)
  return [from, curve ? `It is on ${curve}.` : null, ...issuesText(mzCalibration)]
    .filter(Boolean)
    .join(' ')
}
