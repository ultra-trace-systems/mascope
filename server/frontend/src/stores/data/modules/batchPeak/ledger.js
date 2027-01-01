import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'
import { INSTRUMENT_TYPE_LABELS, MAX_SELECTED_BATCH_PEAKS } from '@/lib/batchChart'

import { api } from '@/api'
import { useData } from '@/lib/store'

import { useBatch } from '../batch'
import { useBatchPeakRun } from './run'

/**
 * Ceiling on how many batch peaks may be selected at once.
 *
 * The ledger below is deliberately unbounded and its tail grows with the batch,
 * so "select all" over it is a gesture with no natural size. Everything the
 * selection touches is priced per selected record - a Plotly trace and a legend
 * entry each, a share of a series request, and, in the shared selection
 * plumbing, a log line and a linear scan - so an unbounded selection is an
 * unbounded amount of work performed on one click. The cap is what lets the
 * ledger stay exhaustive without letting its tail reach any of that; filtering
 * by tier or formula is how the user chooses *which* few hundred.
 *
 * Enforced where the table writes its selection (PaneBrowserBatchPeaks.vue) and
 * again where the chart reads it, since the chart has its own way in.
 */
export { MAX_SELECTED_BATCH_PEAKS }

/**
 * Ledger of a batch's "batch peaks" (cross-sample m/z anchors) -- the selection
 * surface for the peak-centric batch overview. Multi-select here drives which
 * batch peaks the Assignments chart plots, up to MAX_SELECTED_BATCH_PEAKS, so
 * the chart never renders 1000+ traces at once. Metadata only (no per-sample
 * series); the chart fetches the series for the selected peaks.
 */
export const useBatchPeakLedger = defineStore('app.data.batchPeak', () => {
  const name = 'batch_peak'
  const key = 'batch_peak_id'

  // The batch each loaded list was read for. The loader writes the list a
  // load returned as it is: the newest load's, or an older load's that read
  // the same batch and run as the newest and landed before any later one.
  // So a list it writes names its batch here - which, while another batch
  // loads, is not the focused one. A record event writes a list of its own,
  // of the same batch.
  const batchOfRows = new WeakMap()
  // The run each was read for, the same way: null is the live ledger.
  const runOfRows = new WeakMap()
  // The groups each loaded list was read with (`batch_groups`): the rows each
  // of the batch's readings spans, over the whole batch whatever the read
  // filters (docs/dev/assignment_ledger_and_card.md, section 3.5). Kept
  // beside the list it came with, so the groups shown are always the rows'.
  const groupsOfRows = new WeakMap()
  // Each partition's folded samples, read with the list the same way
  // (`partition_samples`): the N a row's sample count is out of.
  const partitionsOfRows = new WeakMap()

  const data = useData(
    name,
    async ({ sample_batch_id, batch_peak_run_id }) => {
      if (!sample_batch_id) return []
      // min_n_present=1: the ledger lists every batch peak so any (even
      // event-specific, low-prevalence) species is selectable; the selection is
      // what limits the plot, and the selection is capped rather than the list.
      // Read whole rather than through the `read` handler, which keeps only
      // the envelope's `data` and would drop the groups served beside it.
      const response = await api.http.get(`/batch-peaks/batch/${sample_batch_id}`, {
        // An earlier run reads off its snapshot; the live ledger names no run.
        params: { min_n_present: 1, ...(batch_peak_run_id ? { batch_peak_run_id } : {}) },
        type: 'load_batch_peak_ledger'
      })
      const body = response?.data ?? {}
      const rows = Array.isArray(body.data) ? body.data : []
      batchOfRows.set(rows, sample_batch_id)
      runOfRows.set(rows, batch_peak_run_id ?? null)
      groupsOfRows.set(rows, Array.isArray(body.batch_groups) ? body.batch_groups : [])
      // A server that predates it serves none: null, and the rows read n alone.
      partitionsOfRows.set(
        rows,
        Array.isArray(body.partition_samples) ? body.partition_samples : null
      )
      return rows
    },
    {
      key,
      deps: () => ({
        sample_batch_id: useBatch().focusedId,
        // An earlier run's ledger is read off its snapshot. The live ledger is
        // undefined here rather than null: a null dependency is one the loader
        // waits on, and there is no run to wait for.
        batch_peak_run_id: useBatchPeakRun().viewingId ?? undefined
      }),
      selection: { mode: 'multiple' },
      // Reload when the arrival fold-in / backfill updates batch peaks.
      events: ['peak_assignment_reload']
    }
  )

  // --- The instrument partition ------------------------------------------------
  //
  // A batch that holds both instrument types has a ledger of each: their
  // intensities are in different units and cannot share a trace. The ledger
  // shows one partition at a time, and the batch chart draws only that one's
  // selection. A batch of one instrument type has one partition, and none of
  // this shows.

  /** The batch's instrument types, in the order the ledger offers them. */
  const instrumentTypes = computed(() => {
    const present = new Set(data.list.value.map((bp) => bp.instrument_type))
    return Object.keys(INSTRUMENT_TYPE_LABELS).filter((type) => present.has(type))
  })
  const instrumentChoice = ref(null)
  /**
   * The partition shown, or null when the batch has only one: the user's
   * choice, else the first the batch holds. A batch of two holds both types,
   * so any choice made is one it has.
   */
  const instrumentType = computed(() => {
    const types = instrumentTypes.value
    if (types.length < 2) return null
    return instrumentChoice.value ?? types[0]
  })
  /** The batch whose rows the ledger holds, which may lag the focused one. */
  const rowsBatch = ref(null)
  /**
   * The run whose ledger the rows are, null for the live one. It may lag the
   * run on view (`viewingId`): the old rows stay while another run's ledger
   * loads, and after that load fails.
   */
  const rowsRun = ref(null)
  /**
   * The batch's groups, read with the rows the ledger holds: a series, the
   * channels of one neutral, a co-variation record's partners, a batch
   * check's pair (`batch_groups`). A list a record event writes keeps the
   * groups of the read it updates.
   */
  const groups = ref([])
  /**
   * Each partition's folded samples, read with the rows the ledger holds:
   * `{ionization_mode_id, intensity_variable, n_samples}` over the whole
   * batch or snapshot (`partition_samples`). Null where the read served none.
   */
  const partitionSamples = ref(null)
  watch(
    data.list,
    (list) => {
      if (batchOfRows.has(list)) rowsBatch.value = batchOfRows.get(list)
      if (runOfRows.has(list)) rowsRun.value = runOfRows.get(list)
      if (groupsOfRows.has(list)) groups.value = groupsOfRows.get(list)
      else if (!list.length) groups.value = []
      if (partitionsOfRows.has(list)) partitionSamples.value = partitionsOfRows.get(list)
      else if (!list.length) partitionSamples.value = null
    },
    { flush: 'sync' }
  )
  // The choice is the batch's own, and is dropped as another batch's rows land:
  // not as the focus moves, since the old batch's rows and selection stay on
  // screen while the new one loads, after a failed load, and come back with
  // their selection when the focus returns before the load lands.
  //
  // A batch going from one type to two - a sample of the other type folding
  // in - keeps showing what was selected rather than hiding it from the chart.
  // The selection's type is taken once, as the second type arrives, and held
  // as the choice: read on every change instead, unticking the last row of it
  // would switch the whole ledger to the other type. Only a reload of the same
  // batch is a fold-in: another batch's rows land before the loader restores
  // the selection onto them, so the selection is still the old batch's.
  watch(
    [rowsBatch, instrumentTypes],
    ([batch, types], [previousBatch, previous] = []) => {
      if (batch !== previousBatch) {
        instrumentChoice.value = null
        return
      }
      if (types.length < 2 || (previous?.length ?? 0) >= 2 || instrumentChoice.value) return
      const selectedType = data.selected.value.find((bp) =>
        types.includes(bp?.instrument_type)
      )?.instrument_type
      if (selectedType) instrumentChoice.value = selectedType
    },
    { flush: 'sync' }
  )
  /** Whether a batch peak is in the partition shown. */
  const inPartition = (bp) =>
    instrumentType.value == null || bp?.instrument_type === instrumentType.value
  /**
   * Show another partition. The selection keeps only that partition's rows,
   * so the chart, which draws the selection, never mixes the two units.
   * @returns {number} how many selected rows of the other partition it dropped
   */
  function showInstrument(type) {
    instrumentChoice.value = type
    const kept = data.selected.value.filter(inPartition)
    const dropped = data.selected.value.length - kept.length
    if (dropped) data.selected.value = kept
    return dropped
  }

  // No tier histogram here. The strip it feeds counts SPECIES rather than
  // anchors, and which anchors are species is decided by resolving the
  // `isotopologue_of` links against the whole loaded list - chains onto their root,
  // a link out of the list back to top level. That resolution lives in the pane
  // (PaneBrowserBatchPeaks.vue), which is also what renders the rows the chips
  // filter, so the count and the rows it promises come from one rule.
  return {
    ...data,
    groups,
    partitionSamples,
    rowsBatch,
    rowsRun,
    instrumentTypes,
    instrumentType,
    inPartition,
    showInstrument
  }
})
