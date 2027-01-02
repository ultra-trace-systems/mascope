import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { SCOPE_BATCH } from '@/lib/ledger/scope.js'
import { useApp } from '@/stores'

import { useBatchLedgerReturn } from './batchLedgerReturn.js'

/**
 * Which batch peak the inspector card's batch scope shows, and the moves
 * between it, the Batch peaks ledger and a sample's card
 * (docs/dev/assignment_ledger_and_card.md, section 4.4, option C).
 *
 * The ledger's m/z and a sample card's *Open the batch peak* open it. Where it
 * is drawn is the layout's: the detail column of the chemistry-first main
 * area (MAS-713) shows it on Whole batch, so `open` switches the ledger's
 * scope there (lib/ledger/scope.js), and the card itself knows nothing of the
 * scope. An opened batch peak counts only while its batch is the focused one.
 */
export const useBatchPeakCard = defineStore('browser.match.batchPeakCard', () => {
  const app = useApp()
  const ledgerReturn = useBatchLedgerReturn()

  const opened = ref(null)
  /** The batch peak the card shows, or null while it is closed. */
  const openId = computed(() =>
    opened.value && opened.value.sample_batch_id === app.data.batch?.focusedId
      ? opened.value.batch_peak_id
      : null
  )

  /**
   * The open batch peak as the batch chart draws it, beside the ticked ones,
   * or null where it cannot: the ledger on screen does not hold it (still
   * loading, or gone from it), or the rows ticked are of the batch's other
   * instrument type, whose intensities its own cannot share an axis with.
   */
  const plottedId = computed(() => {
    if (openId.value == null) return null
    const ledger = app.data.batchPeak
    const record = ledger?.list?.find((bp) => bp.batch_peak_id === openId.value)
    if (!record) return null
    const shown = (bp) => ledger.inPartition?.(bp) ?? true
    return shown(record) || !ledger.selected?.some(shown) ? openId.value : null
  })

  /** The card, just opened, takes the focus on its heading; it clears this. */
  const focusHeading = ref(false)

  // The batch ledger's own way to focus a row's m/z, while it is on screen.
  let focusRow = null
  /**
   * The batch ledger, as it mounts, says how to focus a row's m/z.
   *
   * @param {(batchPeakId: string) => boolean} focus false where the ledger
   *   does not list the batch peak, or draws no rows
   * @returns {() => void} to call as the ledger unmounts
   */
  function registerLedger(focus) {
    focusRow = focus
    return () => {
      if (focusRow === focus) focusRow = null
    }
  }

  /**
   * Open a batch peak's card and bring it forward, the focus on its heading.
   *
   * @param {string} batchPeakId
   */
  function open(batchPeakId) {
    const batchId = app.data.batch?.focusedId
    if (!batchId || !batchPeakId) return
    opened.value = { sample_batch_id: batchId, batch_peak_id: batchPeakId }
    focusHeading.value = true
    app.ui.tab.active = SCOPE_BATCH
  }

  /**
   * The location's restore (`@/lib/location`): show the card an address
   * names, or close it for one that names none. Unlike `open`, the keyboard
   * focus stays where it is and the scope is the address's own.
   *
   * @param {string | null} batchPeakId
   */
  function restore(batchPeakId) {
    const batchId = app.data.batch?.focusedId
    if (!batchId || !batchPeakId) {
      opened.value = null
      focusHeading.value = false
      return
    }
    opened.value = { sample_batch_id: batchId, batch_peak_id: batchPeakId }
  }

  // The card `openFromSample` opened, while the browser's Back it takes is on
  // its way: that entry's address names the card open when the reader left
  // the ledger, or none, and this one wins over it.
  let carried = null

  /**
   * A sample card's way up: the batch peak's card, with the batch's ledger
   * back beside it, by the ledger's own way back (a step of the browser's
   * history). The way back first: it is offered only while the sample's
   * ledger is on screen, which opening the card ends.
   *
   * @param {string} batchPeakId
   */
  function openFromSample(batchPeakId) {
    if (ledgerReturn.available) {
      // Set before the Back: a browser may fire its popstate within the call.
      carried = batchPeakId
      if (ledgerReturn.back() !== 'history') carried = null
    }
    open(batchPeakId)
  }

  /**
   * The location's popstate handler takes the card `openFromSample` asked
   * for, once: it opens that one in place of the entry's, and writes it into
   * the entry.
   *
   * @returns {string | null}
   */
  function takeCarried() {
    const id = carried
    carried = null
    return id
  }

  /**
   * Put the keyboard focus back on the card's row in the batch ledger.
   *
   * @returns {boolean} false where there is no row to go back to: a sample's
   *   ledger is on screen in its place, the batch ledger is loading or failed
   *   to load, or a filter hides the row
   */
  function returnToRow() {
    return openId.value != null && Boolean(focusRow?.(openId.value))
  }

  /**
   * Close the card, the focus back on its row.
   *
   * @returns {boolean} whether the row takes the focus
   */
  function close() {
    const returned = returnToRow()
    opened.value = null
    focusHeading.value = false
    return returned
  }

  return {
    openId,
    plottedId,
    focusHeading,
    registerLedger,
    open,
    restore,
    openFromSample,
    takeCarried,
    returnToRow,
    close
  }
})
