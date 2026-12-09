import { sampleInstrumentType } from '@/lib/utils'

/**
 * The settings of an m/z calibration fit, as the calibration dialog shows
 * them: the parameter each field edits, its name, its unit where it has one,
 * and the range its input allows, in the order the settings pane lays them
 * out. A TOF sample shows fewer of them (`calibrationFields`).
 */
export const CALIBRATION_FIELDS = [
  { key: 'match_score_min', name: 'Min. match score', range: { min: 0, max: 1, step: 0.1 } },
  {
    key: 'refine_window',
    name: 'Refine window',
    unit: 'ppm',
    range: { min: 0, max: 1000, step: 1 }
  },
  {
    key: 'isotope_abundance_min',
    name: 'Min. isotope abundance',
    range: { min: 0, max: 1, step: 0.05 }
  },
  {
    key: 'peak_intensity_min',
    name: 'Min. peak intensity',
    range: { min: 0, max: 100000, step: 1000 }
  },
  {
    key: 'snr_threshold',
    name: 'Min. signal-to-noise ratio',
    range: { min: 0, max: 1000, step: 10 }
  }
]

/**
 * What the dialog shows of the TOF node in place of the two settings it does
 * not read, read-only: the window it looks for each calibrant line in, and the
 * tolerance the line has to sit within of the axis most calibrant ions agree
 * on. Both values are the backend's, from the sample's instrument defaults
 * (`GET /calibration/default_params`).
 */
export const TOF_READ_ONLY_FIELDS = [
  { key: 'search_window_ppm', name: 'Search window', unit: 'ppm', readOnly: true },
  { key: 'mz_error_tolerance', name: 'Residual tolerance', unit: 'ppm', readOnly: true }
]

/**
 * The settings a TOF fit does not read: it holds its lines to no match score,
 * since the score is built from the error on the acquisition axis the search
 * looks past, and it looks for them within its search window, not the refine
 * window.
 */
const NOT_READ_BY_TOF = ['match_score_min', 'refine_window']

/**
 * The fields the calibration dialog shows for a sample: the five settings for
 * an Orbitrap, or for a sample of no known class; for a TOF, the three it
 * reads and the two read-only lines of `TOF_READ_ONLY_FIELDS`. The settings
 * pane lays them out in this order, and the folded settings name them in one
 * line (`calibrationSettingsText`).
 *
 * @param {object|null|undefined} sample - the sample the fit is made for
 * @returns {object[]} entries as `CALIBRATION_FIELDS` has them, a read-only
 *   one with `readOnly: true`
 */
export function calibrationFields(sample) {
  if (sampleInstrumentType(sample) !== 'tof') return CALIBRATION_FIELDS
  return [
    ...CALIBRATION_FIELDS.filter(({ key }) => !NOT_READ_BY_TOF.includes(key)),
    ...TOF_READ_ONLY_FIELDS
  ]
}

/**
 * The value a field shows: a setting's from the dialog's parameters, a
 * read-only line's from the instrument defaults the backend gave.
 *
 * @param {object} field - an entry of `calibrationFields`
 * @param {object} params - the dialog's `mzCalibrationParams`
 * @param {object|null} defaults - the sample's instrument defaults
 * @returns {*} the value, or undefined when there is none yet
 */
export function calibrationFieldValue(field, params, defaults) {
  return (field.readOnly ? defaults : params)?.[field.key]
}

/**
 * A field's label in the settings pane: its name, and its unit in brackets.
 *
 * @param {object} field - an entry of `calibrationFields`
 * @returns {string}
 */
export function calibrationFieldLabel(field) {
  return field.unit ? `${field.name} [${field.unit}]` : field.name
}

/**
 * The settings a fit runs with, in one line: the fields the pane shows for
 * the sample (`calibrationFields`), in its order.
 *
 * @param {object} params - the dialog's `mzCalibrationParams`
 * @param {object} [context]
 * @param {object} [context.sample] - the sample the fit is made for
 * @param {object} [context.defaults] - its instrument defaults, which the
 *   read-only lines show
 * @returns {string} e.g. "Min. match score 0 · Refine window 50 ppm · ..."; a
 *   value not set yet reads as a dash
 */
export function calibrationSettingsText(params, { sample, defaults } = {}) {
  return calibrationFields(sample)
    .map((field) => {
      const { name, unit } = field
      const value = calibrationFieldValue(field, params, defaults)
      if (value === null || value === undefined) return `${name} –`
      return unit ? `${name} ${value} ${unit}` : `${name} ${value}`
    })
    .join(' · ')
}
