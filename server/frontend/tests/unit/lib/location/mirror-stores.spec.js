import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { effectScope, reactive } from 'vue'

// The address-bar mirror and Back on the real data stores: the chain is made
// of useData/useSelection stores, each loading from a fake API that answers
// after a delay set per store, so a list can still be loading when the
// reader moves on. The browser's history is the test environment's own: Back
// steps through the entries the mirror wrote and fires popstate.

const { app, auth } = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return { app: { current: null }, auth: reactive({ user: { id: 'u1' }, login: null }) }
})
vi.mock('@/stores', () => ({ useApp: () => app.current }))
vi.mock('@/stores/auth', () => ({
  useAuth: () => ({
    get user() {
      return auth.user
    },
    onLogin: (callback) => {
      auth.login = callback
    }
  })
}))
vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('@/lib/clipboard', () => ({ copyText: vi.fn(async () => true) }))

import { useData } from '@/lib/store/data'
import { useLocation } from '@/lib/location'

const DEBOUNCE_MS = 300

// One workspace and dataset with three batches. A and B have samples; each
// sample has one peak.
const ROWS = {
  workspace: () => [{ workspace_id: 'w1' }],
  dataset: () => [{ dataset_id: 'd1' }],
  batch: () => ['A', 'B', 'C'].map((id) => ({ sample_batch_id: id })),
  sample: ({ sample_batch_id }) =>
    ({ A: ['a1', 'a2'], B: ['b1'], C: ['c1'] })[sample_batch_id].map((id) => ({
      sample_item_id: id
    })),
  peak: ({ sample_item_id }) => [{ peak_id: `p-${sample_item_id}` }],
  collection: () => [{ target_collection_id: 'tc1' }],
  ion: () => [{ target_ion_id: 'i1' }]
}

// How long each store's load takes, per test.
let latency

const loader = (name) => (params) =>
  new Promise((resolve) => setTimeout(() => resolve(ROWS[name](params)), latency[name]))

let scope

const makeChain = () => {
  const s = {}
  const store = (name, filter, options) => {
    s[name] = reactive(useData(filter, loader(name), options))
    return s[name]
  }
  store('workspace', 'workspace', {
    key: 'workspace_id',
    selection: { mode: 'binary', persist: true }
  })
  store('dataset', 'dataset', {
    key: 'dataset_id',
    deps: () => ({ workspace_id: s.workspace.focusedId }),
    selection: { mode: 'binary', persist: true }
  })
  store('batch', 'batch', {
    key: 'sample_batch_id',
    deps: () => ({ dataset_id: s.dataset.focusedId }),
    selection: { persist: true }
  })
  store('sample', 'sample', {
    key: 'sample_item_id',
    deps: () => ({ sample_batch_id: s.batch.focusedId }),
    selection: { mode: 'multiple', persist: true }
  })
  store('peak', 'peak', {
    key: 'peak_id',
    deps: () => ({ sample_item_id: s.sample.focusedId }),
    selection: { persist: true }
  })
  store('collection', 'match_collection', {
    key: 'target_collection_id',
    deps: () =>
      s.sample.focusedId
        ? { sample_item_id: s.sample.focusedId }
        : { sample_batch_id: s.batch.focusedId },
    selection: { persist: true }
  })
  store('ion', 'match_ion', {
    key: 'target_ion_id',
    deps: () => ({
      target_collection_id: s.collection.focusedId,
      ...(s.sample.focusedId
        ? { sample_item_ids: [s.sample.focusedId] }
        : { sample_batch_id: s.batch.focusedId })
    }),
    selection: { mode: 'multiple', persist: true }
  })
  return s
}

let chain
let location

// Let every load and write due within `ms` happen.
const wait = (ms) => vi.advanceTimersByTimeAsync(ms)
const settle = () => wait(5000)

const query = () => new URLSearchParams(window.location.search)

const openSample = (id) => chain.sample.focus({ sample_item_id: id })
const openBatch = (id) => chain.batch.focus({ sample_batch_id: id })

beforeEach(async () => {
  setActivePinia(createPinia())
  localStorage.clear()
  vi.useFakeTimers()
  latency = { workspace: 50, dataset: 50, batch: 50, sample: 50, peak: 50, collection: 50, ion: 50 }
  window.history.replaceState({ position: 1, current: '/' }, '', '/')
  scope = effectScope()
  scope.run(() => {
    chain = makeChain()
  })
  app.current = reactive({
    data: {
      workspace: chain.workspace,
      dataset: chain.dataset,
      batch: chain.batch,
      sample: chain.sample,
      peak: chain.peak,
      match: {
        collection: chain.collection,
        ion: chain.ion,
        visualized: { ion: null, isotopeSelected: null, set: vi.fn() }
      }
    },
    ui: {
      tab: { active: 'batch', hydrate: vi.fn(), endHydrate: vi.fn() },
      notification: { push: vi.fn() }
    }
  })
  location = useLocation()
  auth.login()
  chain.workspace.load('initialization')
  await settle()
  chain.workspace.focus({ workspace_id: 'w1' })
  await settle()
  chain.dataset.focus({ dataset_id: 'd1' })
  await settle()
})

afterEach(() => {
  location?.$dispose()
  scope.stop()
  vi.useRealTimers()
  window.history.replaceState(null, '', '/')
})

describe('Back on the real stores', () => {
  it('lands on the view before, when pressed while the new one still loads', async () => {
    openBatch('A')
    await settle()
    openBatch('B')
    await settle()

    // b1 opened in B, and Back pressed while its peaks still load.
    latency.peak = 3000
    openSample('b1')
    await wait(DEBOUNCE_MS + 100)
    expect(chain.peak.pending).toBe(true)
    window.history.back()
    await settle()

    expect(chain.batch.focusedId).toBe('B')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().get('b')).toBe('B')
    expect(query().has('s')).toBe(false)
  })

  it('gives a batch left before it loaded an entry of its own', async () => {
    openBatch('A')
    await settle()
    latency.sample = 3000
    openBatch('B')
    await wait(DEBOUNCE_MS + 100)
    openBatch('C')
    await settle()

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('B')
    expect(query().get('b')).toBe('B')
    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
  })

  it('ends two quick Backs on the place of the second', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    openBatch('B')
    await settle()

    // Twice, before A's samples have loaded.
    latency.sample = 2000
    window.history.back()
    await wait(100)
    window.history.back()
    await settle()

    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().get('b')).toBe('A')
    expect(query().has('s')).toBe(false)
    // Forward is still the sample.
    window.history.forward()
    await settle()
    expect(chain.sample.selectedIds).toEqual(['a1'])
  })

  it('keeps the entry gone back to when the reader moves on at once', async () => {
    openBatch('A')
    await settle()
    openBatch('B')
    await settle()

    window.history.back()
    await wait(50)
    openBatch('C')
    await settle()
    expect(query().get('b')).toBe('C')

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(query().get('b')).toBe('A')
  })

  it('keeps the entry gone back to when the reader moves on while lists load', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    openBatch('B')
    await settle()

    // Back onto a1: its peaks are slow, and C is opened while they load.
    latency.peak = 3000
    window.history.back()
    await wait(500)
    expect(chain.sample.selectedIds).toEqual(['a1'])
    expect(chain.peak.pending).toBe(true)
    openBatch('C')
    await settle()

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual(['a1'])
  })

  it('keeps the entry gone back to when a sample is opened while its ions load', async () => {
    openBatch('A')
    await settle()
    chain.collection.focus({ target_collection_id: 'tc1' })
    await settle()
    openBatch('B')
    await settle()

    latency.ion = 3000
    window.history.back()
    await wait(500)
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.ion.pending).toBe(true)
    openSample('a2')
    await settle()
    expect(query().get('s')).toBe('a2')

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().get('c')).toBe('tc1')
  })
})
