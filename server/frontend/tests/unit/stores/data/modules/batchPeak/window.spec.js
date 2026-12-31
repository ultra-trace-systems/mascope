import { describe, it, expect, beforeEach, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The batch ledger narrowed to the scope's window: the series read is asked
// for the window's samples alone, and its records say which batch peaks they
// hold, and in how many of them.
const h = vi.hoisted(() => ({
  post: null,
  flags: { peakAssignment: true },
  scope: null,
  batch: null,
  sample: null,
  ledger: null,
  run: null
}))
vi.mock('@/api', () => ({ api: { http: { post: (...args) => h.post(...args) } } }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return h.flags.peakAssignment
  }
}))
vi.mock('@/stores/ui/scope', () => ({ useScope: () => h.scope }))
vi.mock('@/stores/data/modules/batch', () => ({ useBatch: () => h.batch }))
vi.mock('@/stores/data/modules/sample', () => ({ useSample: () => h.sample }))
vi.mock('@/stores/data/modules/batchPeak/ledger', () => ({ useBatchPeakLedger: () => h.ledger }))
vi.mock('@/stores/data/modules/batchPeak/run', () => ({ useBatchPeakRun: () => h.run }))

import { useBatchPeakWindow } from '@/stores/data/modules/batchPeak/window'

const WINDOW = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }

// A series record as the route serves it, cut to the samples asked for.
const record = (id, sampleIds, { mode = 'm1', unit = 'heights' } = {}) => ({
  batch_peak_id: id,
  ionization_mode_id: mode,
  intensity_variable: unit,
  peak_series: { sample_item_ids: sampleIds }
})

const settle = async () => {
  await nextTick()
  await vi.waitFor(() => expect(useBatchPeakWindow().pending).toBe(false))
  await nextTick()
}

beforeEach(() => {
  h.post = vi.fn(async () => [])
  h.flags.peakAssignment = true
  h.scope = reactive({ active: null })
  h.batch = reactive({ focusedId: 'b1' })
  h.sample = reactive({
    inScope: [
      { sample_item_id: 's1', sample_batch_id: 'b1' },
      { sample_item_id: 's2', sample_batch_id: 'b1' }
    ]
  })
  h.ledger = reactive({ list: [] })
  h.run = reactive({ viewingId: null })
  setActivePinia(createPinia())
})

describe('with no window', () => {
  it('reads nothing, and holds every batch peak', async () => {
    const store = useBatchPeakWindow()
    await settle()

    expect(h.post).not.toHaveBeenCalled()
    expect(store.active).toBe(false)
    expect(store.holds({ batch_peak_id: 'bp1' })).toBe(true)
  })
})

describe('with a window', () => {
  it("asks the series read for the window's samples of the open batch", async () => {
    h.sample.inScope.push({ sample_item_id: 'x', sample_batch_id: 'other' })
    h.scope.active = WINDOW
    useBatchPeakWindow()
    await settle()

    expect(h.post).toHaveBeenCalledTimes(1)
    const [url, body, config] = h.post.mock.calls[0]
    expect(url).toBe('/batch-peaks/records/series')
    expect(body).toEqual({ sample_item_ids: ['s1', 's2'] })
    expect(config).toMatchObject({ use: 'read' })
  })

  it('reads the run on view off its snapshot', async () => {
    h.run.viewingId = 'run-3'
    h.scope.active = WINDOW
    useBatchPeakWindow()
    await settle()

    expect(h.post.mock.calls[0][1]).toEqual({
      sample_item_ids: ['s1', 's2'],
      batch_peak_run_id: 'run-3'
    })
  })

  it("counts each batch peak's samples in the window, and each partition's", async () => {
    h.post = vi.fn(async () => [
      record('bp1', ['s1', 's2']),
      record('bp2', ['s2', 's2']),
      record('bp3', ['s1'], { mode: 'm2' }),
      record('bp4', [])
    ])
    h.scope.active = WINDOW
    const store = useBatchPeakWindow()
    await settle()

    expect(store.active).toBe(true)
    expect(store.countOf({ batch_peak_id: 'bp1' })).toBe(2)
    // A sample counts once, however many members it holds.
    expect(store.countOf({ batch_peak_id: 'bp2' })).toBe(1)
    expect(store.holds({ batch_peak_id: 'bp3' })).toBe(true)
    // Seen in none of the window's samples: not in the window's ledger.
    expect(store.holds({ batch_peak_id: 'bp4' })).toBe(false)
    expect(store.holds({ batch_peak_id: 'bp9' })).toBe(false)
    expect(store.partitionSamplesOf('m1', 'heights')).toBe(2)
    expect(store.partitionSamplesOf('m2', 'heights')).toBe(1)
    expect(store.partitionSamplesOf('m1', 'areas')).toBe(0)
  })

  it('holds no batch peak for a window with no samples, and reads nothing', async () => {
    h.sample.inScope = []
    h.scope.active = WINDOW
    const store = useBatchPeakWindow()
    await settle()

    expect(h.post).not.toHaveBeenCalled()
    expect(store.active).toBe(true)
    expect(store.holds({ batch_peak_id: 'bp1' })).toBe(false)
  })

  it('reads again as the window moves, and lets go when it clears', async () => {
    h.scope.active = WINDOW
    const store = useBatchPeakWindow()
    await settle()

    h.sample.inScope = [{ sample_item_id: 's2', sample_batch_id: 'b1' }]
    await settle()
    expect(h.post).toHaveBeenCalledTimes(2)
    expect(h.post.mock.calls[1][1]).toEqual({ sample_item_ids: ['s2'] })

    h.scope.active = null
    await settle()
    expect(store.active).toBe(false)
    expect(h.post).toHaveBeenCalledTimes(2)
  })

  it('reads again when the ledger reloads', async () => {
    h.scope.active = WINDOW
    useBatchPeakWindow()
    await settle()

    h.ledger.list = [{ batch_peak_id: 'bp1' }]
    await settle()

    expect(h.post).toHaveBeenCalledTimes(2)
  })

  it('keeps only the answer to the newest request', async () => {
    let answerFirst
    h.post = vi
      .fn()
      .mockImplementationOnce(() => new Promise((resolve) => (answerFirst = resolve)))
      .mockImplementationOnce(async () => [record('bp2', ['s2'])])
    h.scope.active = WINDOW
    const store = useBatchPeakWindow()
    await nextTick()

    h.sample.inScope = [{ sample_item_id: 's2', sample_batch_id: 'b1' }]
    await settle()
    answerFirst([record('bp1', ['s1'])])
    await settle()

    expect(store.holds({ batch_peak_id: 'bp2' })).toBe(true)
    expect(store.holds({ batch_peak_id: 'bp1' })).toBe(false)
  })

  it('counts the whole batch, and says so, when the read fails', async () => {
    h.post = vi.fn(async () => {
      throw new Error('down')
    })
    h.scope.active = WINDOW
    const store = useBatchPeakWindow()
    await settle()

    expect(store.active).toBe(false)
    expect(store.error).toBeTruthy()
    expect(store.holds({ batch_peak_id: 'bp1' })).toBe(true)
  })

  it('reads nothing with peak assignment off', async () => {
    h.flags.peakAssignment = false
    h.scope.active = WINDOW
    const store = useBatchPeakWindow()
    await settle()

    expect(h.post).not.toHaveBeenCalled()
    expect(store.active).toBe(false)
  })
})
