import { describe, it, expect, beforeEach, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// Once Explore ships it is one of the sidebar's destinations, and a range
// preset hands the batch's instruments and modes over to it (section 4.6 of
// docs/dev/time_scopes.md). Here Explore is made a destination ahead of time.
vi.mock('@/lib/location/schema', async (importOriginal) => {
  const real = await importOriginal()
  return { ...real, VALID_DESTINATIONS: [...real.VALID_DESTINATIONS, 'explore'] }
})
vi.mock('@/stores/data/modules/batch', () => ({ useBatch: () => reactive({ focusedId: 'b1' }) }))
vi.mock('@/stores/data/modules/sample', () => ({
  useSample: () => reactive({ list: [], selected: [] })
}))

import { useScope, exploreAvailable } from '@/stores/ui/scope'
import { useDestination } from '@/stores/ui/destination'

beforeEach(() => setActivePinia(createPinia()))

describe('a range preset, once Explore is a destination', () => {
  it("opens Explore with the preset's range and the batch's instruments and modes", () => {
    expect(exploreAvailable()).toBe(true)
    const scope = useScope()

    expect(scope.toExplore('24h', { instruments: ['X'], modes: ['m1', 'm2'] })).toBe(true)

    expect(scope.handoff).toEqual({
      v: 1,
      instruments: ['X'],
      modes: ['m1', 'm2'],
      polarity: null,
      range: { kind: 'range', last: 'P1D' }
    })
    expect(useDestination().active).toBe('explore')
  })

  it('hands nothing over for a preset it does not know', () => {
    const scope = useScope()
    expect(scope.toExplore('1y')).toBe(false)
    expect(scope.handoff).toBeNull()
  })
})
