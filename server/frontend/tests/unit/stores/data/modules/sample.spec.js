import { describe, it, expect, beforeEach, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import { API_SLOW_RESPONSE_TIMEOUT } from '@/api/http'

// The delete request answers once the batch peaks the samples were on are
// recomputed, which on a large batch takes longer than the default timeout.
// With the default, the app reports an error for a delete that went through.

const post = vi.fn()
const get = vi.fn()
// The scope of the batch view: a stand-in holding the window in force.
const scope = vi.hoisted(() => ({ current: null }))
vi.mock('@/stores/ui/scope', () => ({ useScope: () => scope.current }))

vi.mock('@/api', () => ({
  api: {
    http: { post: (...args) => post(...args), get: (...args) => get(...args) },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

// '@/api/http' is the real one, for its timeout; what it imports is not needed.
vi.mock('@/lib/runtime.js', () => ({ runtime: { api_path: '' } }))
vi.mock('@/api/client.js', () => ({ api: {} }))
vi.mock('@/stores', () => ({ useApp: vi.fn() }))

vi.mock('@/stores/data/modules/batch', () => ({
  useBatch: () => ({ focusedId: 'batch-1' })
}))

let useSample

beforeEach(async () => {
  scope.current = reactive({ active: null })
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  ;({ useSample } = await import('@/stores/data/modules/sample'))
})

describe('sample store: delete', () => {
  it('waits for the batch peaks to be recomputed', () => {
    useSample().delete({ sample_item_ids: ['s-1', 's-2'] })

    const [url, body, config] = post.mock.calls[0]
    expect(url).toBe('/sample/items/delete')
    expect(body).toEqual({ sample_item_ids: ['s-1', 's-2'] })
    expect(API_SLOW_RESPONSE_TIMEOUT).toBeGreaterThan(20_000)
    expect(config.timeout).toBe(API_SLOW_RESPONSE_TIMEOUT)
  })
})

// The samples of the scope: those starting inside the window brushed on the
// scope strip, else every one. The list itself stays whole, as the batch
// charts index their points by it.
describe('sample store: the samples of the scope', () => {
  const SAMPLES = [
    { sample_item_id: 'a', datetime_utc: '2026-01-01T10:00:00Z', t0: 0, t1: 60 },
    { sample_item_id: 'b', datetime_utc: '2026-01-01T10:20:00Z', t0: 0, t1: 60 },
    { sample_item_id: 'c', datetime_utc: '2026-01-01T10:40:00Z', t0: 0, t1: 60 }
  ]

  it('are every sample with no window, and those inside one with it', async () => {
    get.mockResolvedValue(SAMPLES)
    const sample = useSample()
    await sample.load('test')
    expect(sample.inScope.map((s) => s.sample_item_id)).toEqual(['a', 'b', 'c'])

    scope.current.active = { t0: '2026-01-01T10:10:00Z', t1: '2026-01-01T10:30:00Z' }

    expect(sample.inScope.map((s) => s.sample_item_id)).toEqual(['b'])
    expect(sample.list).toHaveLength(3)
  })
})
