/**
 * Which samples of the table hold MS2: the samples listing gives each sample
 * the number of MS2 groups in its file's inventory (`ms2_group_count`: its
 * polarity's groups whose span meets the sample's window), 0 when there are
 * none. A listing from a server older than the inventory has no such field,
 * which reads as none.
 */

/** The listing's field, and the name of its column in the customizer. */
export const MS2_FIELD = 'ms2_group_count'
export const MS2_LABEL = 'MS2 groups'

/**
 * The sample's MS2 group count, 0 when it has none or the listing says nothing.
 *
 * @param {object} sample - a row of the samples listing
 * @returns {number}
 */
export function ms2GroupCount(sample) {
  const count = Number(sample?.[MS2_FIELD])
  return Number.isFinite(count) && count > 0 ? count : 0
}

/**
 * The marker on the row of a sample that holds MS2 groups, or null for one
 * that holds none.
 *
 * @param {object} sample - a row of the samples listing
 * @returns {{count: number, tooltip: string} | null}
 */
export function ms2Marker(sample) {
  const count = ms2GroupCount(sample)
  if (count === 0) return null
  return { count, tooltip: `${count} MS2 group${count === 1 ? '' : 's'}` }
}

/**
 * How many of the samples hold MS2 groups.
 *
 * @param {Array<object>} samples
 * @returns {number}
 */
export function samplesWithMs2(samples) {
  return (samples ?? []).filter((sample) => ms2GroupCount(sample) > 0).length
}

/**
 * The samples panel's header: the batch's sample count, the count the search
 * leaves when one is typed, and how many of the batch's samples hold MS2 when
 * any do. A batch with none reads as it always has.
 *
 * @param {Array<object>} samples - the batch's samples
 * @param {number | null} shown - the count the search leaves, null for no search
 * @returns {string}
 */
export function samplesPanelLabel(samples, shown = null) {
  const total = samples?.length ?? 0
  const count = shown == null ? `${total}` : `${shown}/${total}`
  const withMs2 = samplesWithMs2(samples)
  return withMs2 > 0 ? `Samples (${count}, ${withMs2} with MS2)` : `Samples (${count})`
}
