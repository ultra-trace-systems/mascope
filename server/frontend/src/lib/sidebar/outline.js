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
 * A batch's label under its month's node: the day and the rest of its name,
 * where the name opens with a date in that month (`2025-08-11 Bromide` in
 * August 2025 reads `11 - Bromide`). The month node says the rest of the
 * date, and the part that tells a day's batches apart is what stays in the
 * sidebar's width. Any other name is the name.
 *
 * @param {string} name
 * @param {string|null} key - the month, `YYYY-MM`
 * @returns {string}
 */
export const dayLabel = (name, key) => {
  const match = /^(\d{4}-\d{2})-(\d{2})(?![\d:])[\s_-]*(.*)$/s.exec(name ?? '')
  if (!match || match[1] !== key) return name
  return match[3] ? `${match[2]} - ${match[3]}` : match[2]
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

/**
 * The outline's nodes that are on screen, top to bottom: each node, then the
 * children of an open one. A node is `{ key, expanded, children }`, whatever
 * level it is (a dataset, a month, a batch, or a level a later outline adds):
 * the keys walk this list, and know nothing of the levels.
 *
 * @param {{ key: string, expanded?: boolean, children?: object[] }[]} nodes
 * @returns {{ node: object, parent: object|null, level: number }[]}
 */
export const visibleNodes = (nodes, parent = null, level = 1, into = []) => {
  for (const node of nodes ?? []) {
    into.push({ node, parent, level })
    if (node.expanded) visibleNodes(node.children, node, level + 1, into)
  }
  return into
}

/**
 * What a key pressed on a node of the outline does, by the WAI-ARIA tree
 * pattern (https://www.w3.org/WAI/ARIA/apg/patterns/treeview/): `focus`
 * another node, by its key; `toggle` (open or close) the node; `select` it,
 * as a click on its name does; or nothing, null. Up and Down step through
 * the visible nodes, Home and End go to the first and last, Right opens a
 * closed node or steps to the first child of an open one, Left closes an open
 * node or steps to its parent, Enter and Space select.
 *
 * @param {ReturnType<typeof visibleNodes>} visible
 * @param {string} key - the focused node's key
 * @param {string} pressed - the event's `key`
 * @returns {{ focus: string } | { toggle: object } | { select: object } | null}
 */
export const treeKey = (visible, key, pressed) => {
  const at = visible.findIndex((entry) => entry.node.key === key)
  if (at < 0) return null
  const { node, parent } = visible[at]
  const expandable = Array.isArray(node.children)
  const to = (entry) => (entry ? { focus: entry.node.key } : null)
  switch (pressed) {
    case 'ArrowDown':
      return to(visible[at + 1])
    case 'ArrowUp':
      return to(visible[at - 1])
    case 'Home':
      return to(visible[0])
    case 'End':
      return to(visible[visible.length - 1])
    case 'ArrowRight':
      if (expandable && !node.expanded) return { toggle: node }
      return expandable && node.children.length ? { focus: node.children[0].key } : null
    case 'ArrowLeft':
      if (expandable && node.expanded) return { toggle: node }
      return parent ? { focus: parent.key } : null
    case 'Enter':
    case ' ':
      return { select: node }
    default:
      return null
  }
}

/**
 * The node the outline's one tab stop is on: the node that had the focus
 * last, while it is on screen; else the node where the app is (the open
 * batch, or the open dataset with no batch open), then the open dataset of
 * the open batch; else the first node.
 *
 * @param {ReturnType<typeof visibleNodes>} visible - nodes with a `state`
 * @param {string|null} last - the key of the node that had the focus last
 * @returns {string|null}
 */
export const tabStop = (visible, last) => {
  const find = (test) => visible.find(({ node }) => test(node))?.node.key
  return (
    (last != null && find((node) => node.key === last)) ||
    find((node) => node.state === 'current') ||
    find((node) => node.state === 'chain') ||
    visible[0]?.node.key ||
    null
  )
}
