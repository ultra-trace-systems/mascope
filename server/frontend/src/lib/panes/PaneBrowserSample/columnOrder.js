/**
 * The sample table's configurable columns: the list the customizer keeps, and
 * the two operations on it worth getting right once.
 */

/**
 * The peak-assignment status badge, a configurable column like the rest: it
 * can be moved and hidden through the customizer, and it defaults to the place
 * `withStatusColumn` gives it.
 */
export const STATUS_COLUMN = Object.freeze({
  field: 'assignment_status',
  kind: 'status',
  label: 'Peak assignment status',
  type: 'status'
})

/**
 * The sample record's internal fields: database keys, which mean something to
 * support but nothing to a user reading the table. Every field ending in `_id`
 * is one (`sample_file_id`, `instrument_function_id`, ...), `filter_id`
 * included: the table labels it "Filter", but it holds a key all the same.
 *
 * The customizer leaves them out of its "All" list and offers them under
 * "Advanced"; a configuration that names one still shows it.
 */
export const INTERNAL_FIELDS = /_id$/

/**
 * Whether a column shows an internal field of the sample record. Only the
 * record's own fields can be: a custom attribute is one the user named, and
 * the status badge is the table's own.
 *
 * @param {{field: string, kind: string}} column
 * @returns {boolean}
 */
export function isInternalColumn({ field, kind }) {
  return kind === 'standard' && INTERNAL_FIELDS.test(field)
}

/** The customizer's tabs, in the order it shows them. */
export const CUSTOMIZER_TABS = Object.freeze(['All', 'Selected', 'Advanced'])

/**
 * The columns the customizer lists under one of its tabs: "All" the columns a
 * user reads, "Advanced" the internal ones, "Selected" those shown now,
 * internal ones included.
 *
 * @param {Array<{field: string, kind: string}>} columns - every column on offer
 * @param {string} tab - one of `CUSTOMIZER_TABS`
 * @param {Array<{field: string}>} [selected] - the columns shown now, none before
 *   the configuration is read
 * @returns {Array} the columns to list
 */
export function columnsForTab(columns, tab, selected = []) {
  if (tab === 'Selected') {
    const shown = new Set(selected.map(({ field }) => field))
    return columns.filter(({ field }) => shown.has(field))
  }
  if (tab === 'Advanced') return columns.filter(isInternalColumn)
  return columns.filter((column) => !isInternalColumn(column))
}

/**
 * The columns with the status badge in its default place - right after the
 * sample name, or first when the name is not shown - unless they hold one
 * already. A stored configuration from before the badge was a column of its
 * own has no entry for it, and would otherwise lose the badge.
 *
 * @param {Array<{field: string, kind: string}>} columns
 * @returns {Array} the same list, or a new one with the badge inserted
 */
export function withStatusColumn(columns) {
  if (columns.some((column) => column.kind === STATUS_COLUMN.kind)) return columns
  const name = columns.findIndex((column) => column.field === 'sample_item_name')
  const at = name < 0 ? 0 : name + 1
  return [...columns.slice(0, at), { ...STATUS_COLUMN }, ...columns.slice(at)]
}

/**
 * The columns with the status badge where peak assignment is on, and without
 * it where it is off: a deployment with the feature off has no assignment
 * status to show, and a configuration stored while it was on still names the
 * badge. Off, the badge is dropped; on, it is kept or put in its default place
 * (`withStatusColumn`).
 *
 * @param {Array<{field: string, kind: string}>} columns
 * @param {boolean} enabled - whether peak assignment is on
 * @returns {Array} the same list, or a new one with the badge added or removed
 */
export function withStatusColumnIf(columns, enabled) {
  if (enabled) return withStatusColumn(columns)
  if (!columns.some((column) => column.kind === STATUS_COLUMN.kind)) return columns
  return columns.filter((column) => column.kind !== STATUS_COLUMN.kind)
}

/**
 * The configurable columns after a header drag.
 *
 * PrimeVue reports the drag and drop indices over ALL displayed columns, the
 * first `leading` of which are fixed and not in this list, so both indices are
 * that many ahead of the list. A drag that starts on a fixed column changes
 * nothing; a drop in front of them lands in the first configurable slot.
 *
 * @param {Array} columns - the customizer's list
 * @param {number} dragIndex - where the dragged column was, over all columns
 * @param {number} dropIndex - where it was dropped, over all columns
 * @param {number} leading - how many fixed columns precede the list
 * @returns {Array} a new list, or the same one when nothing moves
 */
export function reorderColumns(columns, dragIndex, dropIndex, leading) {
  const from = dragIndex - leading
  if (from < 0 || from >= columns.length) return columns
  const to = Math.max(0, Math.min(columns.length - 1, dropIndex - leading))
  if (from === to) return columns
  const next = [...columns]
  const [moved] = next.splice(from, 1)
  next.splice(to, 0, moved)
  return next
}
