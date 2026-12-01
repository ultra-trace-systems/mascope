import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { API_SLOW_RESPONSE_TIMEOUT } from '@/api/http'

// The delete request answers once the batch peaks the samples were on are
// recomputed, which on a large batch takes longer than the default timeout.
// With the default, the app reports an error for a delete that went through.

const post = vi.fn()

vi.mock('@/api', () => ({
  api: {
    http: { post: (...args) => post(...args), get: vi.fn() },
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
