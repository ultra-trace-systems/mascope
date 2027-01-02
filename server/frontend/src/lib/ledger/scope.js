/**
 * The ledger's scope in the chemistry-first main area (MAS-713): This sample,
 * the focused sample's own assignments, or Whole batch, the batch's batch
 * peaks (docs/dev/assignment_ledger_and_card.md, section 2).
 *
 * The scope is the tab store's `active` (stores/ui/tab.js): with peak
 * assignment on, the main area has no chart tabs, and the two values the tab
 * took are the two scopes, the Sample tab's `sample` and the Batch tab's
 * `batch`. So the rules the tab store already keeps are the scope's - a batch
 * that opens shows the whole batch, a sample unfocused leaves This sample -
 * and the location carries the scope in its `tab` (lib/location/schema.js),
 * so a reload and a shared link open on it.
 */

export const SCOPE_SAMPLE = 'sample'
export const SCOPE_BATCH = 'batch'

/**
 * The scope a tab value stands for: `sample` is This sample, anything else
 * the Whole batch, which a batch opens on.
 *
 * @param {string|null|undefined} active - the tab store's `active`
 * @returns {'sample'|'batch'}
 */
export const scopeOf = (active) => (active === SCOPE_SAMPLE ? SCOPE_SAMPLE : SCOPE_BATCH)

/** The scope switch's options, in its order. */
export const SCOPE_LABELS = Object.freeze({
  [SCOPE_SAMPLE]: 'This sample',
  [SCOPE_BATCH]: 'Whole batch'
})

/**
 * The place in the bar over the ledger, beside the scope switch, where the
 * ledger draws its count: PaneBrowserMatch provides the element (a ref) under
 * this key. The switch names the ledger, so the count needs no title and no
 * row of its own (MAS-2017). A ledger mounted without the bar draws it in place.
 */
export const LEDGER_COUNT_HOST = Symbol('ledger count host')
