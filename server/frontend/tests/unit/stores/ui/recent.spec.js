import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

// Recent: the batches this account opened in this browser, newest first,
// once each, kept per account (stores/ui/recent.js).

const mocks = vi.hoisted(() => ({ data: null, auth: null }))
vi.mock('@/stores/data', () => ({ useData: () => mocks.data }))
vi.mock('@/stores/auth', () => ({ useAuth: () => mocks.auth }))

import { RECENT_LIMIT, recentKey, useRecent } from '@/stores/ui/recent'

const WORKSPACE = { workspace_id: 'w1', workspace_name: 'Lab' }
const DATASET = { dataset_id: 'd1', dataset_name: 'Spring' }
const batch = (id, datasetId = 'd1') => ({
  sample_batch_id: id,
  sample_batch_name: `Batch ${id}`,
  dataset_id: datasetId
})

let pinia = null
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useRecent()
}

// Open a batch the way the stores do: its record focused, by id.
const open = async (record) => {
  mocks.data.batch.focused = record
  mocks.data.batch.focusedId = record?.sample_batch_id ?? null
  await nextTick()
}

beforeEach(() => {
  localStorage.clear()
  mocks.auth = reactive({ user: { id: 7 } })
  mocks.data = reactive({
    workspace: { focused: WORKSPACE },
    dataset: { focused: DATASET },
    batch: { focused: null, focusedId: null }
  })
})
afterEach(() => {
  if (pinia) disposePinia(pinia)
  pinia = null
})

describe('the recent batches', () => {
  it('records the batch opened, with its chain and the names it had', async () => {
    const recent = load()

    await open(batch('b1'))

    expect(recent.entries).toEqual([
      expect.objectContaining({
        workspace_id: 'w1',
        workspace_name: 'Lab',
        dataset_id: 'd1',
        dataset_name: 'Spring',
        sample_batch_id: 'b1',
        sample_batch_name: 'Batch b1'
      })
    ])
    expect(Date.parse(recent.entries[0].opened_utc)).not.toBeNaN()
  })

  it('lists the newest first, each batch once', async () => {
    const recent = load()

    await open(batch('b1'))
    await open(batch('b2'))
    await open(batch('b1'))

    expect(recent.entries.map((entry) => entry.sample_batch_id)).toEqual(['b1', 'b2'])
  })

  it(`keeps the last ${RECENT_LIMIT}`, async () => {
    const recent = load()

    for (let i = 0; i < RECENT_LIMIT + 3; i++) await open(batch(`b${i}`))

    expect(recent.entries).toHaveLength(RECENT_LIMIT)
    expect(recent.entries[0].sample_batch_id).toBe(`b${RECENT_LIMIT + 2}`)
  })

  // While another dataset's batches load, the batch store still holds the
  // previous dataset's batch: that is no batch opened.
  it('records nothing for a chain that does not hang together yet', async () => {
    const recent = load()

    await open(batch('b9', 'd-other'))
    await open(null)

    expect(recent.entries).toEqual([])
  })

  it('is read back at the next load, for the same account only', async () => {
    load()
    await open(batch('b1'))
    expect(JSON.parse(localStorage.getItem(recentKey(7)))).toHaveLength(1)

    expect(load().entries.map((entry) => entry.sample_batch_id)).toEqual(['b1'])

    mocks.auth.user = { id: 8 }
    const other = load()
    expect(other.entries).toEqual([])
  })

  it('follows the account signed in, and records nothing with none', async () => {
    const recent = load()
    await open(batch('b1'))

    mocks.auth.user = null
    await nextTick()
    expect(recent.entries).toEqual([])
    await open(batch('b2'))
    expect(recent.entries).toEqual([])

    mocks.auth.user = { id: 7 }
    await nextTick()
    expect(recent.entries.map((entry) => entry.sample_batch_id)).toEqual(['b1'])
  })

  it('reads a damaged list as empty', () => {
    localStorage.setItem(recentKey(7), 'not json')
    expect(load().entries).toEqual([])
    localStorage.setItem(recentKey(7), '{"a":1}')
    expect(load().entries).toEqual([])
  })
})
