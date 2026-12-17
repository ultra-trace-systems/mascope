/**
 * The navigation sidebar's outline, as data: the order datasets and batches
 * are listed in, how an acquisition workspace's batches fold into months, and
 * which node of the chain is where the app is. Free of the stores, so it can
 * be unit tested on its own; the outline store and its components read it.
 */
import { compareBy } from '@/lib/ledger/useLedgerSort.js'

/** Datasets by name, as the dataset table listed them. */
export const sortDatasets = (datasets) => [...(datasets ?? [])].sort(compareBy('dataset_name', 1))

/**
 * Batches by name, descending: the order the batch table opened on, where a
 * name that starts with a date lists the newest first.
 */
export const sortBatches = (batches) =>
  [...(batches ?? [])].sort(compareBy('sample_batch_name', -1))

/**
 * When a batch's samples were measured: its first sample's file, or when the
 * batch was made, for a batch with no sample yet.
 */
export const batchTime = (batch) =>
  batch?.first_sample_datetime_utc ?? batch?.sample_batch_utc_created ?? null

/** `YYYY-MM` of a time in the browser's zone, or null for none. */
export const monthKey = (time) => {
  if (!time) return null
  const date = new Date(time)
  if (Number.isNaN(date.getTime())) return null
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
}

/** "December 2026" for `2026-12`; "Undated" for none. */
export const monthLabel = (key) => {
  if (!key) return 'Undated'
  const [year, month] = key.split('-').map(Number)
  return new Date(year, month - 1, 1).toLocaleString('en-US', { month: 'long', year: 'numeric' })
}

/**
 * An acquisition workspace's batches by month of their samples: newest month
 * first, and within a month the newest batch first. A batch with no time at
 * all goes last, in a group of its own.
 *
 * @param {object[]} batches
 * @returns {{ key: string|null, label: string, batches: object[] }[]}
 */
export const groupByMonth = (batches) => {
  const groups = new Map()
  for (const batch of batches ?? []) {
    const key = monthKey(batchTime(batch))
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(batch)
  }
  const byTime = (a, b) =>
    String(batchTime(b) ?? '').localeCompare(String(batchTime(a) ?? '')) ||
    compareBy('sample_batch_name', -1)(a, b)
  return [...groups.entries()]
    .sort(([a], [b]) => (a === null ? 1 : b === null ? -1 : b.localeCompare(a)))
    .map(([key, members]) => ({ key, label: monthLabel(key), batches: members.sort(byTime) }))
}

/**
 * A dataset's batches in the order the outline lists them, top to bottom: by
 * month and time in an acquisition workspace, by name otherwise. The
 * breadcrumb's previous and next arrows step through this order, so they
 * agree with the outline.
 *
 * @param {object[]} batches
 * @param {boolean} byMonth - whether the workspace is an acquisition one
 * @returns {object[]}
 */
export const outlineOrder = (batches, byMonth) =>
  byMonth ? groupByMonth(batches).flatMap((month) => month.batches) : sortBatches(batches)

/**
 * Where a node stands in the focused chain: `current` for the deepest focused
 * level (the batch, or the dataset when no batch is open), `chain` for a
 * focused level above it, and null for any other node.
 *
 * @param {'dataset'|'batch'} level
 * @param {string} id - the node's record id
 * @param {{ datasetId: string|null, batchId: string|null }} focus
 * @returns {'current'|'chain'|null}
 */
export const nodeState = (level, id, { datasetId, batchId }) => {
  if (level === 'batch') return batchId != null && id === batchId ? 'current' : null
  if (id !== datasetId || datasetId == null) return null
  return batchId != null ? 'chain' : 'current'
}
