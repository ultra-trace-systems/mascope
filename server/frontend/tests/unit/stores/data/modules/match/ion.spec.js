import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// The match ion store's `ionIdsIn`: the target ions a collection holds, as a
// sample reads them. Open match on a ledger row asks it of each of the batch's
// collections (MAS-713). The read takes a collection or ions, never both, so
// the collection's ions are read whole.

vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn(), post: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('@/stores/data/modules/batch', () => ({ useBatch: () => ({ focusedId: null }) }))
vi.mock('@/stores/data/modules/sample', () => ({ useSample: () => ({ focusedId: null }) }))
vi.mock('@/stores/data/modules/match/collection', () => ({
  useMatchCollection: () => ({ focusedId: null })
}))

const { api } = await import('@/api')
const { useMatchIon } = await import('@/stores/data/modules/match/ion')

let store
beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  store = useMatchIon()
})

describe('the match ion store: ionIdsIn', () => {
  it("reads the collection's ions in the sample, and names them", async () => {
    api.http.post.mockResolvedValueOnce([{ target_ion_id: 'ti-1' }, { target_ion_id: 'ti-2' }])

    const ions = await store.ionIdsIn({ sampleId: 's-1', collectionId: 'tc-1' })
    expect([...ions]).toEqual(['ti-1', 'ti-2'])
    // Only the collection: the route refuses a collection and ions together.
    expect(api.http.post).toHaveBeenCalledWith(
      '/match/records/ion',
      { sample_item_ids: ['s-1'], target_collection_id: 'tc-1' },
      expect.objectContaining({ use: 'read' })
    )
  })

  it('names none where the read answers nothing', async () => {
    api.http.post.mockResolvedValueOnce(undefined)
    expect((await store.ionIdsIn({ sampleId: 's-1', collectionId: 'tc-2' })).size).toBe(0)
  })
})
