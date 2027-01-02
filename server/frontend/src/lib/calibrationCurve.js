/**
 * The fixed mass curve a TOF file was calibrated on.
 *
 * A TOF fit is `i = p1 * sqrt(m) + p2`. An instrument whose curve was measured
 * can hold a third parameter, the exponent `p3`, fixed for all its files
 * (`i = p1 * m^p3 + p2`): each file's fit then finds p1 and p2, and its record
 * names the value it held in `quality.model.fixed_p3`. A transferred
 * calibration names it per source, in `transfer.sources[].fixed_p3`. A record
 * without it was fitted with no exponent held, as every file of an instrument
 * without one is.
 */

const isExponent = (value) => typeof value === 'number' && Number.isFinite(value)

/**
 * The exponent a record's calibration holds.
 *
 * @param {object|null|undefined} mzCalibration - a fit, or `sample.mz_calibration`
 * @returns {number|null} the value; null for a fit that held none, and for a
 *   transfer whose sources did not all hold the same one
 */
export function fixedExponent(mzCalibration) {
  const own = mzCalibration?.quality?.model?.fixed_p3
  if (isExponent(own)) {
    return own
  }
  const sources = mzCalibration?.transfer?.sources
  const lent = Array.isArray(sources) ? sources.map((source) => source?.fixed_p3) : []
  return lent.length > 0 && lent.every((value) => isExponent(value) && value === lent[0])
    ? lent[0]
    : null
}

/**
 * The exponent as the badge names it.
 *
 * @param {object|null|undefined} mzCalibration - a fit, or `sample.mz_calibration`
 * @returns {string|null} `the instrument's fixed mass curve (p3 = 0.50003)`;
 *   null where none was held
 */
export function fixedCurveText(mzCalibration) {
  const p3 = fixedExponent(mzCalibration)
  return p3 === null ? null : `the instrument's fixed mass curve (p3 = ${p3})`
}
