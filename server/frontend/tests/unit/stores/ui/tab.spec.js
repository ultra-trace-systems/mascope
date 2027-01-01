import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { reactive, nextTick, watch } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The tab store only watches a few slices of the data store; a reactive stub
// keeps the real (heavy) data store out of this unit test.
const { state, flags } = vi.hoisted(() => ({
  state: { data: null },
  flags: { peakAssignment: false }
}))
vi.mock('@/stores/data', () => ({ useData: () => state.data }))
// A getter so each test can flip the peak-centric assignment flag.
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return flags.peakAssignment
  }
}))

import { useTab, MOVED_FLASH_MS, PICK_GRACE_MS } from '@/stores/ui/tab'

const makeData = () =>
  reactive({
    match: { visualized: { ion: null } },
    sample: { focused: null, list: [], pending: false },
    batch: { focused: null }
  })

describe('tab store: match-tab auto-switch', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    state.data = makeData()
    flags.peakAssignment = false
  })

  it('switches to the match tab when an ion is visualized (flag off)', async () => {
    const tab = useTab()
    tab.active = 'batch'

    state.data.match.visualized.ion = { target_ion_id: 'i1' }
    await nextTick()

    expect(tab.active).toBe('match')
  })

  it('returns to batch when the visualization clears (flag off)', async () => {
    const tab = useTab()
    state.data.batch.focused = { sample_batch_id: 'b1' }
    state.data.match.visualized.ion = { target_ion_id: 'i1' }
    await nextTick()
    expect(tab.active).toBe('match')

    state.data.match.visualized.ion = null
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('keeps the ledger scope when an ion is visualized with peak-centric assignment on', async () => {
    // With the flag on there is no Match tab (MAS-713): the detail column
    // shows a visualized ion in place of the card (the openMatch store's
    // viewOpen), so the visualization still has somewhere to go, and `active`
    // stays the ledger's scope. A move to 'match' would read as Whole batch.
    flags.peakAssignment = true
    const tab = useTab()
    tab.active = 'batch'

    state.data.match.visualized.ion = { target_ion_id: 'i1' }
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('leaves a user working in the sample tab where they are', async () => {
    // The one case the auto-switch defers to: an assignment-first user with the
    // Sample tab open is not yanked into Match by a stray visualization.
    flags.peakAssignment = true
    const tab = useTab()
    tab.active = 'sample'

    state.data.match.visualized.ion = { target_ion_id: 'i1' }
    await nextTick()

    expect(tab.active).toBe('sample')
  })
})

describe('tab store: ending a hold applies the skipped rules (#3551)', () => {
  const ion = { target_ion_id: 'i1' }
  const batch = { sample_batch_id: 'b1' }
  const sample = { sample_item_id: 's1' }

  beforeEach(() => {
    setActivePinia(createPinia())
    state.data = makeData()
    flags.peakAssignment = false
    vi.useRealTimers()
  })

  // A shared link restores the Batch tab; the user opens a match during the
  // hold, then the visualization clears while the watchers stand down.
  const matchClearedDuringHold = async (tab) => {
    tab.hydrate('batch')
    state.data.match.visualized.ion = ion
    tab.active = 'match'
    await nextTick()
    state.data.match.visualized.ion = null
    await nextTick()
    expect(tab.active).toBe('match')
  }

  it('leaves Match for Batch at endHydrate when a batch is focused', async () => {
    state.data.batch.focused = batch
    state.data.sample.list = [sample]
    const tab = useTab()
    await matchClearedDuringHold(tab)

    tab.endHydrate()

    expect(tab.hydrating).toBe(false)
    expect(tab.active).toBe('batch')
  })

  // Batch is the default: Raw files, which was, is a destination of the
  // sidebar now. A tab left with no batch open lands on Batch, which says what
  // it waits for.
  it('leaves Match for Batch at endHydrate with no batch', async () => {
    const tab = useTab()
    await matchClearedDuringHold(tab)

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('leaves Match for Batch at endHydrate when Batch has no samples', async () => {
    state.data.batch.focused = batch
    const tab = useTab()
    await matchClearedDuringHold(tab)

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('applies the rules when the cap ends the hold', async () => {
    vi.useFakeTimers()
    state.data.batch.focused = batch
    state.data.sample.list = [sample]
    const tab = useTab()
    await matchClearedDuringHold(tab)

    vi.advanceTimersByTime(19999)
    expect(tab.hydrating).toBe(true)
    expect(tab.active).toBe('match')

    vi.advanceTimersByTime(1)
    expect(tab.hydrating).toBe(false)
    expect(tab.active).toBe('batch')
    vi.useRealTimers()
  })

  it('applies the rules when the cap ends the hold with no batch', async () => {
    vi.useFakeTimers()
    const tab = useTab()
    await matchClearedDuringHold(tab)

    vi.advanceTimersByTime(20000)

    expect(tab.active).toBe('batch')
    vi.useRealTimers()
  })

  it('leaves Sample for Batch when the sample was unfocused during the hold', async () => {
    state.data.batch.focused = batch
    state.data.sample.list = [sample]
    state.data.sample.focused = sample
    const tab = useTab()
    tab.hydrate('sample')
    state.data.sample.focused = null
    await nextTick()
    expect(tab.active).toBe('sample')

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('leaves Sample for Batch when the batch went too', async () => {
    state.data.sample.list = [sample]
    state.data.sample.focused = sample
    const tab = useTab()
    tab.hydrate('sample')
    state.data.sample.focused = null
    await nextTick()

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('keeps Batch when the samples emptied during the hold', async () => {
    state.data.batch.focused = batch
    state.data.sample.list = [sample]
    const tab = useTab()
    tab.hydrate('batch')
    state.data.sample.list = []
    await nextTick()
    expect(tab.active).toBe('batch')

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('keeps a Batch link whose samples are still loading when the hold ends', async () => {
    // settle() ends the hold once the batch is focused; its samples may not
    // have arrived yet. A pending load is not an empty list: no flicker
    // through the default tab and back (review of #3837).
    state.data.batch.focused = batch
    state.data.sample.pending = true
    const tab = useTab()
    const seen = []
    watch(
      () => tab.active,
      (t) => seen.push(t),
      { flush: 'sync' }
    )
    tab.hydrate('batch')

    tab.endHydrate()
    expect(tab.active).toBe('batch')

    state.data.sample.pending = false
    state.data.sample.list = [sample]
    await nextTick()

    // Batch is the tab a page opens on: the hold and its end move nothing.
    expect(tab.active).toBe('batch')
    expect(seen).toEqual([])
  })

  it('keeps Batch at the hold end when the batch is gone, loading or not', async () => {
    state.data.sample.pending = true
    const tab = useTab()
    tab.hydrate('batch')

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('follows Sample to a Batch whose samples are still loading at the hold end', async () => {
    state.data.batch.focused = batch
    state.data.sample.pending = true
    const tab = useTab()
    tab.hydrate('sample')

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it('keeps Batch when the batch was unfocused during the hold', async () => {
    state.data.batch.focused = batch
    state.data.sample.list = [sample]
    const tab = useTab()
    tab.hydrate('batch')
    state.data.batch.focused = null
    await nextTick()
    expect(tab.active).toBe('batch')

    tab.endHydrate()

    expect(tab.active).toBe('batch')
  })

  it.each([
    ['match', { ion, batch, list: [sample] }],
    ['sample', { batch, list: [sample], focused: sample }],
    ['batch', { batch, list: [sample] }]
  ])('keeps %s when its condition holds at the end of the hold', async (name, s) => {
    state.data.match.visualized.ion = s.ion ?? null
    state.data.batch.focused = s.batch ?? null
    state.data.sample.list = s.list ?? []
    state.data.sample.focused = s.focused ?? null
    const tab = useTab()
    tab.hydrate(name)
    await nextTick()

    tab.endHydrate()

    expect(tab.active).toBe(name)
  })

  it('keeps a hold-time pick to Match whose ion is still visualized', async () => {
    // The pick of #3456 / MAS-1155: the user's Match stays when the hold ends.
    state.data.batch.focused = batch
    state.data.sample.list = [sample]
    const tab = useTab()
    tab.hydrate('batch')
    state.data.match.visualized.ion = ion
    tab.active = 'match'
    await nextTick()

    tab.endHydrate()

    expect(tab.active).toBe('match')
  })

  it('never moves to Match or Batch because something is there', async () => {
    // Samples loaded and an ion visualized during the hold: the watchers that
    // would have moved to Batch or Match fired while standing down, and the
    // end of the hold does not replay them.
    state.data.batch.focused = batch
    state.data.sample.focused = sample
    const tab = useTab()
    tab.hydrate('sample')
    state.data.sample.list = [sample]
    state.data.match.visualized.ion = ion
    await nextTick()

    tab.endHydrate()

    expect(tab.active).toBe('sample')
  })

  it('does nothing at a second endHydrate after the hold ended', async () => {
    const tab = useTab()
    tab.hydrate('sample')
    tab.endHydrate()
    expect(tab.active).toBe('batch')

    tab.active = 'match'
    tab.endHydrate()

    expect(tab.active).toBe('match')
  })
})

describe('tab store: watchers follow the shared rules', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    state.data = makeData()
  })

  it('opens on Batch', () => {
    expect(useTab().active).toBe('batch')
  })

  it('leaves Match for Batch when no batch is focused', async () => {
    const tab = useTab()
    state.data.match.visualized.ion = { target_ion_id: 'i1' }
    await nextTick()
    expect(tab.active).toBe('match')

    state.data.match.visualized.ion = null
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('leaves Sample for Batch when the sample is unfocused', async () => {
    state.data.batch.focused = { sample_batch_id: 'b1' }
    state.data.sample.list = [{ sample_item_id: 's1' }]
    state.data.sample.focused = { sample_item_id: 's1' }
    await nextTick()
    const tab = useTab()
    tab.active = 'sample'

    state.data.sample.focused = null
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('moves to Batch when a focused batch first gets samples', async () => {
    state.data.batch.focused = { sample_batch_id: 'b1' }
    state.data.sample.focused = { sample_item_id: 's1' }
    const tab = useTab()
    tab.active = 'sample'

    state.data.sample.list = [{ sample_item_id: 's1' }]
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('stays on Batch when the samples empty or the batch is unfocused', async () => {
    state.data.batch.focused = { sample_batch_id: 'b1' }
    const tab = useTab()
    state.data.sample.list = [{ sample_item_id: 's1' }]
    await nextTick()
    expect(tab.active).toBe('batch')

    state.data.sample.list = []
    await nextTick()
    expect(tab.active).toBe('batch')

    state.data.batch.focused = null
    await nextTick()
    expect(tab.active).toBe('batch')
  })
})

describe('tab store: a tab picked by hand is kept for a moment', () => {
  const ion = { target_ion_id: 'i1' }
  const batch = { sample_batch_id: 'b1' }
  const sample = { sample_item_id: 's1' }

  beforeEach(() => {
    setActivePinia(createPinia())
    state.data = makeData()
    flags.peakAssignment = false
    vi.useFakeTimers()
  })
  afterEach(() => vi.useRealTimers())

  it('opens the picked tab, with no flash', () => {
    const tab = useTab()
    tab.pick('sample')
    expect(tab.active).toBe('sample')
    expect(tab.moved).toBe(null)
  })

  // Open match, then a click on Batch while the match still loads.
  it('does not follow a visualized ion inside the window', async () => {
    const tab = useTab()
    tab.active = 'match'
    tab.pick('batch')
    vi.advanceTimersByTime(PICK_GRACE_MS - 1)

    state.data.match.visualized.ion = ion
    await nextTick()

    expect(tab.active).toBe('batch')
    expect(tab.moved).toBe(null)
  })

  it('follows a visualized ion once the window is over', async () => {
    const tab = useTab()
    tab.pick('batch')
    vi.advanceTimersByTime(PICK_GRACE_MS)

    state.data.match.visualized.ion = ion
    await nextTick()

    expect(tab.active).toBe('match')
  })

  it.each([false, true])(
    'keeps Sample as the samples first load inside the window only (flag %s)',
    async (on) => {
      flags.peakAssignment = on
      state.data.batch.focused = batch
      state.data.sample.focused = sample
      const tab = useTab()
      tab.pick('sample')

      state.data.sample.list = [sample]
      await nextTick()
      expect(tab.active).toBe('sample')

      state.data.sample.list = []
      await nextTick()
      vi.advanceTimersByTime(PICK_GRACE_MS)
      state.data.sample.list = [sample]
      await nextTick()
      expect(tab.active).toBe('batch')
    }
  )

  it.each([false, true])(
    'leaves a picked Sample at once when it is disabled (flag %s)',
    async (on) => {
      flags.peakAssignment = on
      state.data.sample.focused = sample
      const tab = useTab()
      tab.pick('sample')

      state.data.sample.focused = null
      await nextTick()

      expect(tab.active).toBe('batch')
    }
  )

  it('leaves a picked Match at once when it is disabled', async () => {
    state.data.match.visualized.ion = ion
    const tab = useTab()
    tab.pick('match')

    state.data.match.visualized.ion = null
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  // Sample with no sample focused: the samples' watcher finds a picked tab
  // that is disabled, and does not keep it.
  it('does not hold a picked tab that has nothing to show', async () => {
    state.data.batch.focused = batch
    const tab = useTab()
    tab.pick('sample')

    state.data.sample.list = [sample]
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('holds the picked tab only, not one an action opened after it', async () => {
    state.data.batch.focused = batch
    state.data.match.visualized.ion = ion
    const tab = useTab()
    tab.pick('batch')
    tab.active = 'match'

    state.data.sample.list = [sample]
    await nextTick()

    expect(tab.active).toBe('batch')
  })

  it('forgets the pick when told to', async () => {
    const tab = useTab()
    tab.pick('batch')
    tab.forgetPick()

    state.data.match.visualized.ion = ion
    await nextTick()

    expect(tab.active).toBe('match')
  })

  it('forgets the pick at a location restore', async () => {
    const tab = useTab()
    tab.pick('batch')
    tab.hydrate('batch')
    tab.endHydrate()

    state.data.match.visualized.ion = ion
    await nextTick()

    expect(tab.active).toBe('match')
  })

  it('keeps a pick made during a hold past the end of the hold', async () => {
    const tab = useTab()
    tab.hydrate('batch')
    tab.pick('batch')
    tab.endHydrate()

    state.data.match.visualized.ion = ion
    await nextTick()

    expect(tab.active).toBe('batch')
  })
})

describe('tab store: an automatic switch marks the tab it moved to', () => {
  const ion = { target_ion_id: 'i1' }
  const batch = { sample_batch_id: 'b1' }
  const sample = { sample_item_id: 's1' }

  beforeEach(() => {
    setActivePinia(createPinia())
    state.data = makeData()
    flags.peakAssignment = false
    vi.useFakeTimers()
  })
  afterEach(() => vi.useRealTimers())

  it('marks Match for the length of the flash', async () => {
    const tab = useTab()
    state.data.match.visualized.ion = ion
    await nextTick()
    expect(tab.moved).toBe('match')

    vi.advanceTimersByTime(MOVED_FLASH_MS - 1)
    expect(tab.moved).toBe('match')
    vi.advanceTimersByTime(1)
    expect(tab.moved).toBe(null)
  })

  it('gives a second move its whole flash', async () => {
    const tab = useTab()
    state.data.match.visualized.ion = ion
    await nextTick()
    vi.advanceTimersByTime(MOVED_FLASH_MS - 1)
    state.data.match.visualized.ion = null
    await nextTick()

    vi.advanceTimersByTime(1)
    expect(tab.moved).toBe('batch')
  })

  it('marks Batch when the samples first load over another tab', async () => {
    state.data.batch.focused = batch
    state.data.sample.focused = sample
    const tab = useTab()
    tab.active = 'sample'
    state.data.sample.list = [sample]
    await nextTick()
    expect(tab.moved).toBe('batch')
  })

  it('marks the tab the end of a hold moved to', async () => {
    const tab = useTab()
    tab.hydrate('sample')
    expect(tab.moved).toBe(null)
    tab.endHydrate()
    expect(tab.moved).toBe('batch')
  })

  it('marks nothing when the tab was already open', async () => {
    state.data.batch.focused = batch
    const tab = useTab()
    state.data.sample.list = [sample]
    await nextTick()
    expect(tab.moved).toBe(null)
  })
})
