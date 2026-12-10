/**
 * The points a TOF fit was made on, as the calibration dialog lists them.
 *
 * A TOF fit lists in its quality block, `quality.points`, every calibrant
 * line it chose from: each line the match filters let through, with
 *
 * - `ion`: the ion's formula;
 * - `target_mz`, `observed_mz`: the line's exact m/z, and the m/z of the peak
 *   matched to it on the axis the file carried before the fit;
 * - `residual_ppm`: how far the fit puts the peak from the exact m/z;
 * - `snr`: the peak's signal-to-noise ratio;
 * - `retained`: whether the fit kept the line, or left it out as disagreeing
 *   with the others;
 * - `neighbour`: the nearest other peak of the polarity, its distance from the
 *   line's peak in FWHM (`distance_fwhm`) and its intensity over the line's
 *   (`ratio`);
 * - `c13_below`: the peak 1.003355 Th below the line's, how far its 13C line
 *   sits from the line's peak in FWHM (`distance_fwhm`), the centroid shift
 *   that 13C line would cause (`shift_ppm`), and whether that shift is an
 *   upper bound (`bound`): the peak below is no line of the collection, so
 *   its carbon count is the most a chain of its mass holds. The shift is the
 *   one an unresolved 13C line would cause: past about one FWHM the line is
 *   resolved and the shift overstates, so it is read with the distance.
 *
 * `quality.missing` lists the collection's lines the fit did not get: each
 * with its `ion`, its exact m/z (`target_mz`), and `capped`, whether the
 * brightness cap left it out rather than no peak being matched.
 *
 * The record keeps them, so a line that has started to read off shows there
 * even when the fit left it out. `quality.span` is the exact m/z of the
 * lowest and highest line kept. An Orbitrap fit, and a TOF fit recorded
 * before the points were, list none: the dialog then shows the rows the fit
 * itself sent (`stats`), the lines it kept.
 */

/**
 * The calibrant lines of a fit or record.
 *
 * @param {object|null|undefined} mzCalibration - a fit, or `sample.mz_calibration`
 * @returns {object[]|null} `quality.points`, or null where there are none
 */
export function calibrationPoints(mzCalibration) {
  const points = mzCalibration?.quality?.points
  return Array.isArray(points) ? points : null
}

// A row of the fit's own stats is a line it kept: found again by the exact
// m/z and the peak it was matched to, which are the point's
const rowKey = (mz, observed) => `${mz}|${observed}`

/**
 * What the table's "In fit" column says of a row.
 *
 * @type {{ kept: string, leftOut: string, notMatched: string, capped: string }}
 */
export const IN_FIT = {
  kept: 'yes',
  leftOut: 'left out',
  notMatched: 'not matched',
  capped: 'left out by the cap'
}

/**
 * The centroid shift a line's peak below would cause, as the table shows it:
 * signed, in ppm, and "up to" where it is an upper bound.
 *
 * @param {object|null|undefined} below - a point's `c13_below`
 * @returns {string|null} `+3.2` or `up to -1.4`; null where there is no shift
 */
export function c13ShiftText(below) {
  const shift = below?.shift_ppm
  if (shift == null) {
    return null
  }
  const text = `${shift >= 0 ? '+' : ''}${shift.toFixed(1)}`
  return below.bound ? `up to ${text}` : text
}

/**
 * The rows of the dialog's calibrant table for a fit that lists its points.
 *
 * One row per point, kept or left out, in the columns the table shows for
 * the lines a fit keeps: the error before the fit and the m/z after it follow
 * from the point. A kept line's share of the TIC is in the fit's own row for
 * it, and a line left out has none. Each point also shows what sits beside
 * its peak: the nearest other peak in FWHM and intensity, and the 13C line of
 * the peak below, its distance in FWHM and the shift it would cause. They are readings: no row is marked by them.
 *
 * With them, one row per line the fit did not get (`quality.missing`), its
 * ion and exact m/z alone, not matched or left out by the brightness cap. The
 * rows go by exact m/z, the missing lines among the points. The fit's summary
 * row, its means, comes last.
 *
 * @param {object|null|undefined} fit - the fit previewed (`mzFit.current`)
 * @param {object[]|null|undefined} stats - its rows (`mzFit.stats`): one per
 *   line kept, then the summary
 * @returns {object[]|null} the rows, each with `type` `point` or `summary`;
 *   null for a fit that lists no points
 */
export function calibrationPointRows(fit, stats) {
  const points = calibrationPoints(fit)
  if (points === null) {
    return null
  }
  const shares = new Map(
    (stats ?? [])
      .filter((row) => row.mz != null)
      .map((row) => [rowKey(row.mz, row.sample_peak_mz), row.calibrant_to_tic])
  )
  const rows = points.map((point) => {
    const target = point.target_mz
    const before = point.observed_mz == null ? null : (1e6 * (point.observed_mz - target)) / target
    const after = point.residual_ppm
    return {
      type: 'point',
      ion: point.ion,
      mz: target,
      sample_peak_mz: point.observed_mz,
      match_mz_error: before,
      calibration_mz: after == null ? null : target * (1 + after * 1e-6),
      calibration_mz_error: after,
      mz_error_diff: before == null || after == null ? null : Math.abs(after) - Math.abs(before),
      snr: point.snr,
      calibrant_to_tic: shares.get(rowKey(target, point.observed_mz)) ?? null,
      retained: point.retained,
      in_fit: point.retained ? IN_FIT.kept : IN_FIT.leftOut,
      neighbour_fwhm: point.neighbour?.distance_fwhm ?? null,
      neighbour_ratio: point.neighbour?.ratio ?? null,
      c13_fwhm: point.c13_below?.distance_fwhm ?? null,
      c13_shift: c13ShiftText(point.c13_below)
    }
  })
  const missing = fit?.quality?.missing
  const lost = (Array.isArray(missing) ? missing : []).map((line) => ({
    type: 'missing',
    ion: line.ion,
    mz: line.target_mz,
    sample_peak_mz: null,
    match_mz_error: null,
    calibration_mz: null,
    calibration_mz_error: null,
    mz_error_diff: null,
    snr: null,
    calibrant_to_tic: null,
    retained: false,
    in_fit: line.capped ? IN_FIT.capped : IN_FIT.notMatched,
    neighbour_fwhm: null,
    neighbour_ratio: null,
    c13_fwhm: null,
    c13_shift: null
  }))
  const summary = (stats ?? []).at(-1)
  // By exact m/z; a sort that keeps the points' own order where it ties
  const lines = [...rows, ...lost].sort((a, b) => a.mz - b.mz)
  return summary && summary.mz === undefined ? [...lines, { ...summary, type: 'summary' }] : lines
}

/**
 * The m/z span a fit's kept lines cover, for the sample's badge.
 *
 * @param {object|null|undefined} mzCalibration - `sample.mz_calibration`
 * @returns {string|null} `m/z 41–228`, or null for a record without a span
 */
export function calibrationSpanText(mzCalibration) {
  const span = mzCalibration?.quality?.span
  if (!Array.isArray(span) || span[0] == null || span[1] == null) {
    return null
  }
  return `m/z ${span[0].toFixed(0)}–${span[1].toFixed(0)}`
}
