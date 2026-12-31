import { computed, ref, shallowRef, watch } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { peakAssignmentEnabled } from '@/lib/features'

import { useScope } from '../../../ui/scope'
import { useBatch } from '../batch'
import { useSample } from '../sample'
import { useBatchPeakLedger } from './ledger'
import { useBatchPeakRun } from './run'

/** The key of a partition: its ionization mode and intensity unit, as the ledger keys it. */
export const partitionKey = (mode, unit) => `${mode ?? ''}|${unit ?? ''}`

/**
 * The batch ledger narrowed to the scope's window (docs/dev/time_scopes.md,
 * section 4.1): per batch peak, how many of the window's samples it is seen
 * in, and per partition, how many of the window's samples it folded. The
 * ledger's own rows count the whole batch, and carry no per-sample series; the
 * series read does, so it is asked for the window's samples alone
 * (`POST /batch-peaks/records/series` with `sample_item_ids`), which returns
 * each batch peak seen in them with its series cut to them.
 *
 * Nothing is read without a window. Until the counts of the window in force
 * have arrived, `active` is false and the ledger counts the whole batch.
 */
export const useBatchPeakWindow = defineStore('app.data.batchPeakWindow', () => {
  // What to read: the open batch, the run on view and the window's samples.
  const request = computed(() => {
    if (!peakAssignmentEnabled) return null
    const span = useScope().active
    const batch = useBatch().focusedId
    if (!span || !batch) return null
    const ids = useSample()
      .inScope.filter((sample) => sample.sample_batch_id === batch)
      .map((sample) => sample.sample_item_id)
    return { batch, run: useBatchPeakRun().viewingId ?? null, ids }
  })
  const key = computed(() => (request.value ? JSON.stringify(request.value) : null))

  // Batch peak id -> the window's samples it is seen in.
  const counts = shallowRef(new Map())
  // Partition key -> the window's samples folded into it.
  const partitions = shallowRef(new Map())
  // The request the counts above answer.
  const countsFor = ref(null)
  const pending = ref(false)
  const error = ref(null)

  /** Whether the ledger reads the window: a window in force, its counts in. */
  const active = computed(() => key.value != null && countsFor.value === key.value)

  /** Whether a batch peak is seen in the window; every one is with none. */
  const holds = (batchPeak) => !active.value || countOf(batchPeak) > 0
  /** The window's samples a batch peak is seen in. */
  const countOf = (batchPeak) => counts.value.get(batchPeak?.batch_peak_id) ?? 0
  /** The window's samples folded into a partition. */
  const partitionSamplesOf = (mode, unit) => partitions.value.get(partitionKey(mode, unit)) ?? 0

  const settle = (forKey, nextCounts, nextPartitions) => {
    counts.value = nextCounts
    partitions.value = nextPartitions
    countsFor.value = forKey
  }

  let token = 0
  async function load() {
    const req = request.value
    const forKey = key.value
    const mine = ++token
    error.value = null
    if (!req) {
      pending.value = false
      settle(null, new Map(), new Map())
      return
    }
    if (!req.ids.length) {
      pending.value = false
      settle(forKey, new Map(), new Map())
      return
    }
    pending.value = true
    try {
      const records = await api.http.post(
        '/batch-peaks/records/series',
        {
          sample_item_ids: req.ids,
          ...(req.run ? { batch_peak_run_id: req.run } : {})
        },
        { use: 'read', type: 'load_batch_peak_window' }
      )
      if (mine !== token) return
      if (!Array.isArray(records)) throw new Error('The window could not be read')
      const nextCounts = new Map()
      const folded = new Map()
      for (const record of records) {
        const seen = new Set(record.peak_series?.sample_item_ids ?? [])
        if (!seen.size) continue
        nextCounts.set(record.batch_peak_id, seen.size)
        const partition = partitionKey(record.ionization_mode_id, record.intensity_variable)
        const samples = folded.get(partition) ?? new Set()
        for (const id of seen) samples.add(id)
        folded.set(partition, samples)
      }
      const nextPartitions = new Map([...folded].map(([partition, ids]) => [partition, ids.size]))
      settle(forKey, nextCounts, nextPartitions)
    } catch (caught) {
      if (mine !== token) return
      error.value = caught
      settle(null, new Map(), new Map())
    } finally {
      if (mine === token) pending.value = false
    }
  }

  watch(key, load, { immediate: true })
  // A reload of the ledger (a fold-in, a pass) moves the counts too.
  watch(
    () => useBatchPeakLedger().list,
    () => {
      if (key.value) load()
    }
  )

  return { active, pending, error, holds, countOf, partitionSamplesOf, load }
})
