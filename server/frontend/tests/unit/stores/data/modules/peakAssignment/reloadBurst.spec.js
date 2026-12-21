import { describe, it, expect, beforeEach, vi } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The card through a burst of reload events (a batch pass sends several, each
// one a read of the sample's ledger). The card reads the focused row and its
// detail; both follow the rows, so they are the new ones as soon as the first
// read of the burst lands. When only the newest read could write, nothing
// landed until the burst ended: the card stayed on the rows from before it,
// and a second undo from it was refused as stale.

// Ledger pages wait for the test to release them, in any order; the detail
// read answers at once with the row's tier as the ledger last served it.
const pages = []
let detailTier = 'before'
const get = vi.fn((url) => {
  if (url.includes('/assignment/')) {
    return Promise.resolve({ data: { data: [{ peak_assignment_id: 'pa-b', tier: detailTier }] } })
  }
  return new Promise((resolve) => pages.push(resolve))
})
vi.mock('@/api', () => ({
  api: {
    http: { get: (...args) => get(...args), post: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))
vi.mock('@/stores/data/modules/sample', () => ({ useSample: () => ({ focusedId: 'si-1' }) }))
vi.mock('@/stores/data/modules/peakAssignment/run', () => ({
  usePeakAssignmentRun: () => ({
    focused: { peak_assignment_run_id: 'run-1', sample_item_id: 'si-1', status: 'completed' }
  })
}))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: {}, onLogin: vi.fn() }) }))

const { usePeakAssignment } = await import('@/stores/data/modules/peakAssignment/assignment')

const rows = (tier) => [
  { peak_assignment_id: 'pa-a', sample_item_id: 'si-1', sample_peak_id: 'p-a', tier },
  { peak_assignment_id: 'pa-b', sample_item_id: 'si-1', sample_peak_id: 'p-b', tier }
]
const page = (tier) => ({ data: { data: rows(tier), total: 2 } })

beforeEach(() => {
  setActivePinia(createPinia())
  pages.length = 0
  detailTier = 'before'
  get.mockClear()
})

describe('peakAssignment store through a burst of reloads', () => {
  it('puts the card on the rows of the first read that lands, not on those from before', async () => {
    const store = usePeakAssignment()
    const first = store.load('initialization')
    pages[0](page('before'))
    await first
    store.focus(store.list[1])
    await store.loadDetail(store.focused)
    expect(store.detailOf('pa-b').tier).toBe('before')

    // Three reloads, the reads overlapping; the first lands while two run.
    const burst = [
      store.load('socket event'),
      store.load('socket event'),
      store.load('socket event')
    ]
    detailTier = 'undone'
    pages[1](page('undone'))
    await burst[0]
    await nextTick()

    expect(store.pending).toBe(true)
    // The ledger keeps the rows drawn through the rest of the burst.
    expect(store.reloading).toBe(true)
    expect(store.focused.sample_peak_id).toBe('p-b')
    expect(store.focused.tier).toBe('undone')
    // The detail cached from before the burst went with its rows: the card
    // reads it again, and gets the new one.
    expect(store.detailOf('pa-b')).toBeNull()
    await store.loadDetail(store.focused)
    expect(store.detailOf('pa-b').tier).toBe('undone')
  })
})
