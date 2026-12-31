import { defineStore } from 'pinia'

import { INSTRUMENT_TYPE_LABELS, MAX_SELECTED_BATCH_PEAKS } from '@/lib/batchChart'
import { useApp } from '@/stores'

/**
 * Plot a sample ledger row's species in the batch chart, or take it out.
 *
 * The batch chart draws the Batch peaks ledger's selection, so this is that
 * selection edited from the sample ledger one species at a time: the row's
 * peak folded into a batch peak (`batch_peak_id`, looked up on read for a
 * run's row and carried by a derived one), and that batch peak is what gets
 * selected. The ledger's cap holds here as it does in the Batch peaks pane -
 * the chart draws at most `MAX_SELECTED_BATCH_PEAKS` species - and a species
 * the ledger has not loaded is said rather than silently skipped. On a batch
 * of both instrument types the chart draws one at a time, so a species of the
 * other type switches the ledger to that type, and the user is told.
 */
export const useBatchChartSelection = defineStore('browser.match.batchChartSelection', () => {
  const app = useApp()
  const ledger = () => app.data.batchPeak

  const notify = (message, status = 'warning') =>
    app.ui.notification.push({ type: 'batch_chart_selection', message, status })

  /** Whether the row's peak is in the batch ledger at all. */
  const canPlot = (row) => Boolean(row?.batch_peak_id)

  /** Whether the row's species is in the batch chart now. */
  const isPlotted = (row) =>
    canPlot(row) && Boolean(ledger()?.isSelected({ batch_peak_id: row.batch_peak_id }))

  /**
   * Add the row's species to the batch chart, or remove it when it is there.
   * @returns {boolean} whether the selection changed
   */
  function toggle(row) {
    if (!canPlot(row)) return false
    const key = { batch_peak_id: row.batch_peak_id }
    const store = ledger()
    if (store.isSelected(key)) {
      store.unselect(key)
      return true
    }
    const record = store.list.find((bp) => bp.batch_peak_id === row.batch_peak_id)
    if (!record) {
      notify(
        'The Batch peaks ledger has not loaded this species yet. Open it first: ' +
          'click Whole batch in the bar above this ledger.'
      )
      return false
    }
    if (!store.inPartition(record)) {
      const from = INSTRUMENT_TYPE_LABELS[store.instrumentType]
      const to = INSTRUMENT_TYPE_LABELS[record.instrument_type]
      const dropped = store.showInstrument(record.instrument_type)
      notify(
        dropped
          ? `The batch chart now draws the batch's ${to} species; its ${from} ones are ` +
              'in another unit and were taken out of the chart.'
          : `The Batch peaks ledger now shows the batch's ${to} species.`,
        'info'
      )
    }
    if (store.selected.length >= MAX_SELECTED_BATCH_PEAKS) {
      notify(
        `The batch chart is full at ${MAX_SELECTED_BATCH_PEAKS} species; ` +
          'take one out in the Batch peaks ledger first.'
      )
      return false
    }
    store.select(key)
    return true
  }

  /**
   * Plot a group's batch peaks in the batch chart, in place of what it plots:
   * the lens's *Plot the group* and the card's *Plot them*
   * (docs/dev/assignment_ledger_and_card.md, section 3.5). The chart draws
   * one instrument type at a time, so the type of the group's first batch
   * peak is the one shown; the cap holds; and members the ledger has not
   * loaded, or of the other type, are said rather than skipped silently.
   *
   * @param {Array<string>} batchPeakIds - the group's members
   * @returns {number} how many batch peaks the chart now plots
   */
  function plotGroup(batchPeakIds) {
    const store = ledger()
    const wanted = new Set(batchPeakIds ?? [])
    const list = store?.list ?? []
    // An isotope line is its family's species, which its family's row plots;
    // the Batch peaks ledger keeps none in the selection.
    const listed = new Set(list.map((bp) => bp.batch_peak_id))
    const isLine = (bp) => bp.line_owner_id != null && listed.has(bp.line_owner_id)
    const records = list.filter((bp) => wanted.has(bp.batch_peak_id) && !isLine(bp))
    if (!records.length) {
      notify(
        'The Batch peaks ledger has not loaded these species yet. Open it first: ' +
          'click Whole batch in the bar above this ledger.'
      )
      return 0
    }
    if (!store.inPartition(records[0])) {
      const to = INSTRUMENT_TYPE_LABELS[records[0].instrument_type]
      store.showInstrument(records[0].instrument_type)
      notify(`The batch chart now draws the batch's ${to} species.`, 'info')
    }
    const shown = records.filter((bp) => store.inPartition(bp))
    const plotted = shown.slice(0, MAX_SELECTED_BATCH_PEAKS)
    store.selected = plotted
    const species = [...wanted].filter((id) => {
      const bp = list.find((row) => row.batch_peak_id === id)
      return !bp || !isLine(bp)
    }).length
    const left = species - plotted.length
    if (left) {
      notify(
        `${plotted.length} of the group's ${species} batch peaks are plotted. ` +
          `The rest ${left === 1 ? 'is' : 'are'} not loaded, of the other instrument type, ` +
          `or over the chart's limit of ${MAX_SELECTED_BATCH_PEAKS}.`,
        'info'
      )
    }
    return plotted.length
  }

  return { canPlot, isPlotted, toggle, plotGroup }
})
