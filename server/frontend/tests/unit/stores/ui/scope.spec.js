import { describe, it, expect, beforeEach, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The scope of the batch view: the whole open batch, or a window inside it.
// The batch and sample stores are stand-ins holding what the scope reads.
const stores = vi.hoisted(() => ({ batch: null, sample: null }))
vi.mock('@/stores/data/modules/batch', () => ({ useBatch: () => stores.batch }))
vi.mock('@/stores/data/modules/sample', () => ({ useSample: () => stores.sample }))

import { useScope, SCOPE_KEY, RANGE_PRESETS, exploreAvailable } from '@/stores/ui/scope'
import { useDestination } from '@/stores/ui/destination'

const WINDOW = { t0: '2026-01-01T10:10:00Z', t1: '2026-01-01T10:40:00Z' }
const sample = (id, utc) => ({ sample_item_id: id, datetime_utc: utc, t0: 0, t1: 60 })
const INSIDE = sample('in', '2026-01-01T10:20:00Z')
const OUTSIDE = sample('out', '2026-01-01T09:00:00Z')

beforeEach(() => {
  localStorage.clear()
  stores.batch = reactive({ focusedId: 'b1' })
  stores.sample = reactive({ list: [INSIDE, OUTSIDE], selected: [] })
  setActivePinia(createPinia())
})

describe('the window', () => {
  it('opens on the whole batch', () => {
    expect(useScope().active).toBeNull()
  })

  it('is set on the open batch, and cleared back to the whole batch', () => {
    const scope = useScope()

    scope.setWindow(WINDOW)
    expect(scope.active).toEqual(WINDOW)

    scope.clear()
    expect(scope.active).toBeNull()
  })

  it('takes no window without a batch open, or for what is no window', () => {
    const scope = useScope()
    scope.setWindow(WINDOW)
    scope.setWindow({ t0: WINDOW.t1, t1: WINDOW.t0 })
    expect(scope.active).toBeNull()

    stores.batch.focusedId = null
    scope.setWindow(WINDOW)
    expect(scope.active).toBeNull()
  })

  // What the list hides is not what the sample ledger reads.
  it('lets go of the selected samples outside it', () => {
    stores.sample.selected = [INSIDE, OUTSIDE]

    useScope().setWindow(WINDOW)

    expect(stores.sample.selected).toEqual([INSIDE])
  })

  it('leaves a selection inside it as it was', () => {
    // Written to only when something is let go: a write would be a new
    // selection for every watcher of it.
    const writes = vi.fn()
    let selected = [INSIDE]
    stores.sample = {
      list: [INSIDE, OUTSIDE],
      get selected() {
        return selected
      },
      set selected(next) {
        writes(next)
        selected = next
      }
    }

    useScope().setWindow(WINDOW)

    expect(writes).not.toHaveBeenCalled()
  })
})

describe('the window and its batch', () => {
  it('is the scope only while its batch is open', async () => {
    const scope = useScope()
    // A link's window is held for its batch before the chain gets there.
    scope.apply(WINDOW, 'b2')
    expect(scope.active).toBeNull()

    stores.batch.focusedId = 'b2'
    await nextTick()
    expect(scope.active).toEqual(WINDOW)
  })

  it('is left behind when another batch opens', async () => {
    const scope = useScope()
    scope.setWindow(WINDOW)

    stores.batch.focusedId = 'b2'
    await nextTick()
    stores.batch.focusedId = 'b1'
    await nextTick()

    expect(scope.active).toBeNull()
  })

  it('outlasts the batch going away while another loads', async () => {
    const scope = useScope()
    scope.apply(WINDOW, 'b2')

    stores.batch.focusedId = null
    await nextTick()
    stores.batch.focusedId = 'b2'
    await nextTick()

    expect(scope.active).toEqual(WINDOW)
  })

  it('takes no window from a location that names no batch', () => {
    stores.batch.focusedId = null
    const scope = useScope()

    scope.apply(WINDOW, null)

    expect(scope.active).toBeNull()
  })

  it('is cleared by a location that names none, as Back to the whole batch', () => {
    const scope = useScope()
    scope.setWindow(WINDOW)

    scope.apply(null, 'b1')

    expect(scope.active).toBeNull()
  })
})

describe('the window kept in this browser', () => {
  it('is written with its batch, and removed when cleared', async () => {
    const scope = useScope()
    scope.setWindow(WINDOW)
    await nextTick()
    expect(JSON.parse(localStorage.getItem(SCOPE_KEY))).toEqual({ batch: 'b1', ...WINDOW })

    scope.clear()
    await nextTick()
    expect(localStorage.getItem(SCOPE_KEY)).toBeNull()
  })

  it('is read back at the next page load', () => {
    localStorage.setItem(SCOPE_KEY, JSON.stringify({ batch: 'b1', ...WINDOW }))

    expect(useScope().active).toEqual(WINDOW)
  })

  it('is ignored without its batch, even with no batch open', () => {
    stores.batch.focusedId = null
    localStorage.setItem(SCOPE_KEY, JSON.stringify({ batch: null, ...WINDOW }))

    expect(useScope().active).toBeNull()
  })

  it('is ignored when it is not ours', () => {
    for (const stored of ['{', JSON.stringify(WINDOW), JSON.stringify({ batch: 'b1', t0: 'x' })]) {
      localStorage.setItem(SCOPE_KEY, stored)
      setActivePinia(createPinia())
      expect(useScope().active).toBeNull()
    }
  })
})

describe('the range presets', () => {
  it('run from 30 minutes to 6 months, then Custom and Now', () => {
    expect(RANGE_PRESETS.map((p) => p.label)).toEqual([
      '30 min',
      '24 h',
      '7 d',
      '30 d',
      '6 mo',
      'Custom',
      'Now'
    ])
  })

  // Explore is not a destination yet: the seam is there, and does nothing.
  it('hand nothing over while Explore is not a destination', () => {
    expect(exploreAvailable()).toBe(false)
    const scope = useScope()

    expect(scope.toExplore('24h', { instruments: ['X'], modes: ['m1'] })).toBe(false)
    expect(scope.handoff).toBeNull()
    expect(useDestination().active).toBeNull()
  })
})
