/**
 * The units intensities are labelled in. The backend names them, per sample,
 * in a sample row's `intensity_units` (`mascope_backend.api.lib.intensity_units`):
 * the frontend keeps no rule of its own and shows what it is served, or no unit
 * where it is served none.
 *
 * The quantities: `spectrum` (a point of the averaged spectrum), `spectrum_sum`
 * (that point in a chart's Sum mode), `height`, `area`, `intensity` (what the
 * matching and assignment results sum: a height on an Orbitrap, an area on a
 * TOF) and `intensity_sum` (that intensity in a chart's Sum mode). The two sums
 * are served only where the Sum mode means something, on a TOF: a chart offers
 * the mode where they are (`charts/sumMode.js`).
 */

/**
 * The unit a sample's values of one quantity are in.
 *
 * @param {object|null|undefined} sample A sample row as `GET /samples` serves it
 * @param {string} quantity One of the quantities above
 * @returns {string|null} The unit, or null when none is served
 */
export function sampleUnit(sample, quantity) {
  return sample?.intensity_units?.[quantity] ?? null
}

/**
 * The unit of one sample, found by its id among a list of sample rows.
 *
 * @param {object[]|null|undefined} samples Sample rows
 * @param {string|null|undefined} sampleItemId The sample's id
 * @param {string} quantity One of the quantities above
 * @returns {string|null}
 */
export function unitOfSample(samples, sampleItemId, quantity) {
  if (!sampleItemId || !samples) return null
  return sampleUnit(
    samples.find((sample) => sample?.sample_item_id === sampleItemId),
    quantity
  )
}

/**
 * The unit every sample shares, for a label that speaks for all of them at
 * once, such as a chart's axis: null when they differ (a batch of Orbitrap and
 * TOF samples) or when none is known, so the axis names no unit rather than
 * one that is wrong for some of its points.
 *
 * @param {object[]|null|undefined} samples Sample rows
 * @param {string} quantity One of the quantities above
 * @returns {string|null}
 */
export function sharedUnit(samples, quantity) {
  const units = new Set((samples ?? []).map((sample) => sampleUnit(sample, quantity)))
  return units.size === 1 ? [...units][0] : null
}

/**
 * A text with its unit after it, or the text alone when there is no unit.
 *
 * @param {string} text
 * @param {string|null|undefined} unit
 * @returns {string}
 */
export function withUnit(text, unit) {
  return unit ? `${text} ${unit}` : text
}

/**
 * An axis title with its unit in brackets, or the title alone.
 *
 * @param {string} title
 * @param {string|null|undefined} unit
 * @returns {string}
 */
export function axisTitle(title, unit) {
  return unit ? `${title} [${unit}]` : title
}
