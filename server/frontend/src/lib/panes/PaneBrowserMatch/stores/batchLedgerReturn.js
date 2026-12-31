import { computed, onScopeDispose, ref } from 'vue'
import { defineStore } from 'pinia'

import { SCOPE_BATCH, SCOPE_SAMPLE, scopeOf } from '@/lib/ledger/scope.js'
import { locationFromQuery } from '@/lib/location/url'
import { useApp } from '@/stores'

/**
 * The key this store's entries take in `history.state`, beside vue-router's.
 */
export const HISTORY_KEY = 'mascopeLedger'

/**
 * The way back from a sample's Assignments ledger to its batch's Batch peaks
 * ledger, as a step of the browser's history.
 *
 * The two ledgers are one pane that swaps on the scope switch
 * (PaneBrowserMatch, lib/ledger/scope.js): the batch's on Whole batch, the
 * sample's on This sample. Going back is switching to Whole batch; the sample
 * stays focused, and the detail column's spectrum shows it. The Batch peaks
 * ledger keeps its filters, its sort and its selection in stores that outlive
 * the pane, so they are as the reader left them; what this store adds is the
 * row they came from (selected and scrolled to, `reveal`) and an entry in the
 * browser's history for each step, so its Back and Forward buttons move
 * between the two ledgers as the in-app control does.
 *
 * An entry's state names the level, the batch, the sample and the row, beside
 * vue-router's own fields in the same `history.state` (the entry's position
 * among them, which its popstate handler reads), never over them. This store
 * pushes an entry without a URL of its own: it takes the address of the entry
 * it leaves, and the location's address-bar mirror (`@/lib/location`) then
 * fills it with the location it shows, keeping this store's mark.
 *
 * So both stores answer the browser's Back and Forward onto such an entry.
 * The location's handler runs first (its store is made in `App.vue`, before
 * the pane's) and drives the stores to the entry's address, the scope with
 * them (the location's `tab`): the sample's entry opens the sample on This
 * sample, the batch ledger's switches to Whole batch. This store's handler
 * then adds what the address does not carry, the row to reveal and the
 * origin, and does not depend on the sample being still open when it runs.
 * Where the two disagree, the address wins: the mirror rewrites an entry's
 * address when the reader opens another sample in place, from the sample
 * table, and leaves its mark naming the sample they opened from the row.
 */
export const useBatchLedgerReturn = defineStore('browser.match.batchLedgerReturn', () => {
  const app = useApp()

  /**
   * Where the reader left the batch ledger from: the batch, the batch peak
   * whose row they opened and the sample that opened in. Null when the sample
   * ledger was reached another way.
   */
  const origin = ref(null)

  /**
   * The batch peak the Batch peaks ledger should select and scroll into view
   * when it shows next, or null. The ledger clears it once done.
   */
  const reveal = ref(null)

  const inSampleScope = () => scopeOf(app.ui.tab?.active) === SCOPE_SAMPLE

  /**
   * The sample whose ledger is on screen: the focused one, on This sample.
   * On Whole batch a sample may be focused too, for the spectrum, and no
   * sample's ledger is open.
   */
  const openSampleId = () => (inSampleScope() ? app.data.sample.focusedId : null)

  /**
   * Whether the sample's ledger offers the way back: a sample of a focused
   * batch is open on This sample, and that batch has a Batch peaks ledger to
   * go back to.
   */
  const available = computed(
    () =>
      Boolean(app.data.batch.focusedId) &&
      Boolean(openSampleId()) &&
      (app.data.batchPeak?.list?.length ?? 0) > 0
  )

  /** The row to bring back: the one the reader opened this sample from. */
  const originRow = () => {
    const from = origin.value
    return from &&
      from.sample_batch_id === app.data.batch.focusedId &&
      from.sample_item_id === app.data.sample.focusedId
      ? from.batch_peak_id
      : null
  }

  const entryOf = (state) => state?.[HISTORY_KEY] ?? null
  const replaceEntry = (entry) => {
    const state = window.history.state ?? {}
    window.history.replaceState({ ...state, [HISTORY_KEY]: entry }, '')
  }
  // The new entry continues vue-router's own bookkeeping: one position on,
  // with nothing ahead of it.
  const pushEntry = (entry) => {
    const state = window.history.state ?? {}
    window.history.pushState(
      {
        ...state,
        back: state.current ?? null,
        forward: null,
        replaced: false,
        scroll: null,
        position: (state.position ?? 0) + 1,
        [HISTORY_KEY]: entry
      },
      ''
    )
  }

  // The open sample's entry: the current one, with its mark, where it is that
  // sample's, else a new one.
  const sampleEntry = (batchId, sampleId) => {
    const entry = entryOf(window.history.state)
    return entry?.level === 'sample' && entry.batchId === batchId && entry.sampleId === sampleId
      ? entry
      : { level: 'sample', batchId, sampleId, batchPeakId: originRow() }
  }

  const showBatch = (batchPeakId) => {
    reveal.value = batchPeakId ?? null
    app.ui.tab.active = SCOPE_BATCH
  }

  /**
   * The batch ledger opens a sample from a row: mark the entry it leaves as
   * the batch ledger's and push one for the sample's. Call it before the
   * sample is focused.
   *
   * The batch peak's card opens one too, and can do so with another sample
   * open on This sample: the entry it leaves is then that sample's, so Back
   * returns to it, and the new one lies over no batch ledger. With the same
   * sample open, the entry stays and takes the row. A row other than the one
   * it had costs it its mark: the batch ledger's entry behind it names the old
   * row. On Whole batch no sample's ledger is open, a sample focused for the
   * spectrum or not, so the entry it leaves is the batch ledger's.
   *
   * @param {string} batchPeakId - the row's batch peak
   * @param {string} sampleItemId - the sample it opens
   */
  function leaveFromRow(batchPeakId, sampleItemId) {
    const batchId = app.data.batch.focusedId
    if (!batchId || !sampleItemId) return
    const rowId = batchPeakId ?? null
    const openId = openSampleId()
    const left = openId
      ? sampleEntry(batchId, openId)
      : { level: 'batch', batchId, batchPeakId: rowId }
    origin.value = {
      sample_batch_id: batchId,
      batch_peak_id: rowId,
      sample_item_id: sampleItemId
    }
    if (openId === sampleItemId) {
      replaceEntry(
        left.batchPeakId === rowId
          ? left
          : { level: 'sample', batchId, sampleId: openId, batchPeakId: rowId }
      )
      return
    }
    replaceEntry(left)
    // Marked where it is pushed over the batch ledger's entry: the one sample
    // entry the control may leave with the browser's own Back.
    pushEntry({
      level: 'sample',
      batchId,
      sampleId: sampleItemId,
      batchPeakId: rowId,
      ...(openId ? {} : { overBatch: true })
    })
  }

  /**
   * The scope switch's This sample: the focused sample's ledger in place of
   * the batch's, as a step of the browser's history over the batch ledger's,
   * so Back returns to it as it does from a sample a row opened.
   */
  function showSample() {
    const sampleId = app.data.sample.focusedId
    if (!app.data.batch.focusedId || !sampleId || inSampleScope()) return
    leaveFromRow(null, sampleId)
    app.ui.tab.active = SCOPE_SAMPLE
  }

  /**
   * The inspector card stepped to another member of the row's batch peak:
   * the reader still came from that row, now in this sample.
   *
   * @param {string} sampleItemId - the sample the step opened
   */
  function stepped(sampleItemId) {
    if (!origin.value || !sampleItemId) return
    origin.value = { ...origin.value, sample_item_id: sampleItemId }
    const entry = entryOf(window.history.state)
    if (entry?.level === 'sample') replaceEntry({ ...entry, sampleId: sampleItemId })
  }

  /**
   * The control's way back. When this entry is the one `leaveFromRow` pushed
   * over the batch ledger's (its `overBatch` mark), it is the browser's own
   * Back, so the two agree; otherwise it pushes the batch ledger as a new
   * entry, so Back returns to this sample. The sample entry that fallback
   * leaves behind carries no mark: what is behind it may be another page, or
   * nothing, and the browser's Back would leave the app.
   *
   * @returns {'history' | 'pushed' | null} how it went back: by the browser's
   *   Back, whose popstate is still to come; by an entry of its own, Whole
   *   batch on screen at once; or not at all, with no sample's ledger open
   */
  function back() {
    const batchId = app.data.batch.focusedId
    const sampleId = openSampleId()
    if (!batchId || !sampleId) return null
    const entry = entryOf(window.history.state)
    if (
      entry?.level === 'sample' &&
      entry.overBatch === true &&
      entry.batchId === batchId &&
      entry.sampleId === sampleId
    ) {
      window.history.back()
      return 'history'
    }
    const batchPeakId = originRow()
    replaceEntry({ level: 'sample', batchId, sampleId, batchPeakId })
    pushEntry({ level: 'batch', batchId, batchPeakId })
    showBatch(batchPeakId)
    return 'pushed'
  }

  // The browser's Back or Forward onto one of this store's entries. Only in
  // the batch it was written for: elsewhere the entry names nothing on screen.
  // The store itself is made only where the assignment ledgers are drawn, by
  // the ledgers and what they open, so with peak assignment off it never
  // listens.
  function onPopState(event) {
    const entry = entryOf(event.state)
    if (!entry || entry.batchId !== app.data.batch.focusedId) return
    if (entry.level === 'batch') {
      // The row is the entry's whatever the scope: the location's own handler
      // may have switched to Whole batch already.
      reveal.value = entry.batchPeakId ?? null
      app.ui.tab.active = SCOPE_BATCH
      return
    }
    if (entry.level === 'sample') {
      // The reader moved on from the mark's sample in place: the address
      // names the one they were on, and the location's handler opens it.
      const addressed = locationFromQuery(window.location.search).samples
      if (addressed.length > 0 && !addressed.includes(entry.sampleId)) {
        origin.value = null
        return
      }
      const sample = app.data.sample.list.find((s) => s.sample_item_id === entry.sampleId)
      if (!sample) return
      origin.value = entry.batchPeakId
        ? {
            sample_batch_id: entry.batchId,
            batch_peak_id: entry.batchPeakId,
            sample_item_id: entry.sampleId
          }
        : null
      if (app.data.sample.focusedId !== entry.sampleId) app.data.sample.focus(sample)
      app.ui.tab.active = SCOPE_SAMPLE
    }
  }
  window.addEventListener('popstate', onPopState)
  onScopeDispose(() => window.removeEventListener('popstate', onPopState))

  return { origin, reveal, available, leaveFromRow, showSample, stepped, back }
})
