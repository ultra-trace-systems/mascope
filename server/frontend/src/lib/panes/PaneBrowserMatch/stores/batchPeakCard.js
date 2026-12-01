import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { useApp } from '@/stores'

import { useBatchLedgerReturn } from './batchLedgerReturn.js'

/**
 * Which batch peak the inspector card's batch scope shows, and the moves
 * between it, the Batch peaks ledger and a sample's card
 * (docs/dev/assignment_ledger_and_card.md, section 4.4, option C).
 *
 * The ledger's m/z and a sample card's *Open the batch peak* open it. Where it
 * is drawn is the layout's: `open` brings forward the tab that holds it, and
 * the card itself knows nothing of the tab. An opened batch peak counts only
 * while its batch is the focused one.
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
    app.ui.matchMode.mode = 'assignments'
    app.ui.tab.active = 'batch'
  }

  /**
   * A sample card's way up: the batch peak's card, with the batch's ledger
   * back beside it, by the ledger's own way back (a step of the browser's
   * history).
   *
   * @param {string} batchPeakId
   */
  function openFromSample(batchPeakId) {
    open(batchPeakId)
    if (ledgerReturn.available) ledgerReturn.back()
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

  return { openId, focusHeading, registerLedger, open, openFromSample, returnToRow, close }
})
