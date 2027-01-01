import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// A mutable holder so the mocked useApp() returns whatever the test sets up.
const { app, flags } = vi.hoisted(() => ({
  app: { current: null },
  flags: { peakAssignment: false }
}))
vi.mock('@/stores', () => ({ useApp: () => app.current }))
// The store registers a shared-link import hook on login; stub auth so the
// real auth store (and its api/runtime imports) stay out of this unit test.
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ onLogin: vi.fn() }) }))
// The visualization restore is deliberately NOT gated on the feature flag - the
// Match tab coexists with assignment. A getter keeps the flag settable per test
// so the restore can be exercised with it on as well as off.
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return flags.peakAssignment
  }
}))

import { OPEN_MESSAGE, useLocation } from '@/lib/location'

const makeStore = (overrides = {}) => ({
  focusedId: null,
  selectedIds: [],
  list: [],
  focus: vi.fn(),
  unfocus: vi.fn(),
  select: vi.fn(),
  lazyFocus: vi.fn(),
  lazySelect: vi.fn(),
  ...overrides
})

const makeApp = () => ({
  data: {
    workspace: makeStore(),
    dataset: makeStore(),
    batch: makeStore(),
    sample: makeStore(),
    peak: makeStore(),
    match: {
      collection: makeStore(),
      ion: makeStore(),
      visualized: { ion: null, isotopeSelected: null, set: vi.fn() }
    }
  },
  ui: {
    tab: { active: 'batch', hydrate: vi.fn(), endHydrate: vi.fn() },
    // The scope's window (stores/ui/scope.js): none, the whole batch.
    scope: { active: null, apply: vi.fn() },
    // The sidebar's destination store, as stores/ui/destination.js has it.
    destination: {
      active: null,
      go(destination) {
        this.active = destination ?? null
      }
    }
  }
})

describe('useLocation.read', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('derives a Location from the live stores', () => {
    app.current = makeApp()
    Object.assign(app.current.data.workspace, { focusedId: 'w1' })
    Object.assign(app.current.data.dataset, { focusedId: 'd1' })
    Object.assign(app.current.data.batch, { focusedId: 'b1' })
    Object.assign(app.current.data.sample, { selectedIds: ['s1', 's2'] })
    Object.assign(app.current.data.match.collection, { focusedId: 'c1' })
    Object.assign(app.current.data.match.ion, { selectedIds: ['i1', 'i2'] })
    app.current.data.match.visualized.ion = { target_ion_id: 'i2' }
    app.current.data.match.visualized.isotopeSelected = { target_isotope_id: 'iso1' }
    app.current.ui.tab.active = 'match'

    const loc = useLocation().read()

    expect(loc).toMatchObject({
      workspace: 'w1',
      dataset: 'd1',
      batch: 'b1',
      samples: ['s1', 's2'],
      collection: 'c1',
      ions: ['i1', 'i2'],
      visualizedIon: 'i2', // the visualized ion, distinct from the table selection
      isotope: 'iso1',
      tab: 'match',
      destination: null
    })
  })

  it("reads the sidebar's destination", () => {
    app.current = makeApp()
    app.current.ui.destination.active = 'raw-files'

    expect(useLocation().read().destination).toBe('raw-files')
  })

  it("reads the finder's filter while the finder is open, and no other time", () => {
    app.current = makeApp()
    const filter = { v: 1, polarity: ['+'] }
    app.current.data.finder = { filter, setFilter: vi.fn() }
    app.current.ui.destination.active = 'find-samples'
    expect(useLocation().read().filter).toEqual(filter)

    app.current.ui.destination.active = null
    expect(useLocation().read().filter).toBeNull()
  })

  // The scope store answers with the open batch's window alone, so the
  // location carries what is on screen.
  it("reads the scope's window with the batch", () => {
    app.current = makeApp()
    Object.assign(app.current.data.batch, { focusedId: 'b1' })
    const window = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }
    app.current.ui.scope.active = window

    expect(useLocation().read().window).toEqual(window)

    app.current.ui.scope.active = null
    expect(useLocation().read().window).toBeNull()
  })
})

describe('useLocation.apply', () => {
  beforeEach(() => setActivePinia(createPinia()))

  // A shared link to Raw files opens on it at once, whatever the chain behind
  // it still loads; a link with no destination is the batch.
  it("opens the link's destination, and the batch for a link with none", () => {
    app.current = makeApp()
    const { ui } = app.current

    useLocation().apply({ workspace: 'w1', destination: 'raw-files' })
    expect(ui.destination.active).toBe('raw-files')

    useLocation().apply({ workspace: 'w1', dataset: 'd1', batch: 'b1' })
    expect(ui.destination.active).toBe(null)
  })

  it('gives the finder its filter, a link to it with none everything, and any other nothing', () => {
    app.current = makeApp()
    const setFilter = vi.fn()
    app.current.data.finder = { filter: { v: 1 }, setFilter }
    const filter = { v: 1, polarity: ['+'] }

    useLocation().apply({ destination: 'find-samples', filter })
    expect(app.current.ui.destination.active).toBe('find-samples')
    expect(setFilter).toHaveBeenLastCalledWith(filter)

    useLocation().apply({ destination: 'find-samples' })
    expect(setFilter).toHaveBeenLastCalledWith(null)

    useLocation().apply({ workspace: 'w1', destination: 'raw-files' })
    expect(setFilter).toHaveBeenCalledTimes(2)
  })

  // The window is held with the batch the link names, before the chain gets
  // there; a link with none is the whole batch, and clears one in force.
  it("hands the link's window to the scope with the link's batch", () => {
    app.current = makeApp()
    const { ui } = app.current
    const window = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }

    useLocation().apply({ workspace: 'w1', dataset: 'd1', batch: 'b1', window })
    expect(ui.scope.apply).toHaveBeenLastCalledWith(window, 'b1')

    useLocation().apply({ workspace: 'w1', dataset: 'd1', batch: 'b1' })
    expect(ui.scope.apply).toHaveBeenLastCalledWith(null, 'b1')
  })

  it('applies a resident level immediately and queues absent ones', () => {
    app.current = makeApp()
    const { data } = app.current
    // Only the workspace has loaded its records at apply time.
    data.workspace.list = [{ workspace_id: 'w1' }]

    useLocation().apply({ workspace: 'w1', dataset: 'd1', batch: 'b1' })

    // resident -> immediate focus
    expect(data.workspace.focus).toHaveBeenCalledWith({ workspace_id: 'w1' })
    expect(data.workspace.lazyFocus).not.toHaveBeenCalledWith({ workspace_id: 'w1' })
    // not yet loaded -> queued
    expect(data.dataset.lazyFocus).toHaveBeenCalledWith({ dataset_id: 'd1' })
    expect(data.batch.lazyFocus).toHaveBeenCalledWith({ sample_batch_id: 'b1' })
  })

  it('queues a multi-select level via lazySelect when not resident', () => {
    app.current = makeApp()
    const { data } = app.current

    useLocation().apply({ samples: ['s1', 's2'] })

    expect(data.sample.lazySelect).toHaveBeenCalledWith(['s1', 's2'])
    expect(data.sample.select).not.toHaveBeenCalled()
  })

  it('selects a resident multi-select level immediately', () => {
    app.current = makeApp()
    const { data } = app.current
    data.sample.list = [{ sample_item_id: 's1' }, { sample_item_id: 's2' }]

    useLocation().apply({ samples: ['s1', 's2'] })

    expect(data.sample.unfocus).toHaveBeenCalled()
    expect(data.sample.select).toHaveBeenCalledWith(
      { sample_item_id: 's1' },
      { sample_item_id: 's2' }
    )
    expect(data.sample.lazySelect).not.toHaveBeenCalledWith(['s1', 's2'])
  })

  it('drops a target an earlier apply queued, at every level', () => {
    app.current = makeApp()
    const { data } = app.current
    data.batch.list = [{ sample_batch_id: 'b1' }]
    const location = useLocation()

    location.apply({ batch: 'b1', samples: ['s1'], collection: 'c1' })
    expect(data.sample.lazySelect).toHaveBeenLastCalledWith(['s1'])
    expect(data.match.collection.lazyFocus).toHaveBeenLastCalledWith({ target_collection_id: 'c1' })

    // A second apply, before those loaded: none of them may land over it.
    location.apply({ batch: 'b1' })
    expect(data.sample.lazySelect).toHaveBeenLastCalledWith(null)
    expect(data.match.collection.lazyFocus).toHaveBeenLastCalledWith(null)
  })

  it('clears a level whose target is empty', () => {
    app.current = makeApp()
    const { data } = app.current
    data.workspace.list = [{ workspace_id: 'w1' }]

    useLocation().apply({ workspace: 'w1' }) // no dataset/batch/...

    expect(data.dataset.unfocus).toHaveBeenCalled()
    expect(data.batch.unfocus).toHaveBeenCalled()
  })

  it('restores the visualization for the visualized ion once its context is ready', () => {
    app.current = makeApp()
    const { data } = app.current
    // Pretend the whole context is already resident and focused.
    data.sample.focusedId = 's1'
    data.match.collection.focusedId = 'c1'
    data.match.ion.list = [{ target_ion_id: 'i2' }]

    useLocation().apply({
      samples: ['s1'],
      collection: 'c1',
      ions: ['i1', 'i2'],
      visualizedIon: 'i2',
      isotope: 'iso1'
    })

    expect(data.match.visualized.set).toHaveBeenCalledWith({
      sampleId: 's1',
      collectionId: 'c1',
      ionId: 'i2',
      isotopeId: 'iso1'
    })
  })

  it('restores the visualization with peak-centric assignment on too', () => {
    // The two paradigms coexist, so the Match tab is rendered either way and a
    // shared link carrying a visualized ion opens it either way. Gating this on
    // the flag once made every such link degrade to a bare chain focus on an
    // assignment deployment, which is what this pins against.
    flags.peakAssignment = true
    try {
      app.current = makeApp()
      const { data } = app.current
      data.sample.focusedId = 's1'
      data.match.collection.focusedId = 'c1'
      data.match.ion.list = [{ target_ion_id: 'i2' }]

      useLocation().apply({
        samples: ['s1'],
        collection: 'c1',
        ions: ['i1', 'i2'],
        visualizedIon: 'i2',
        isotope: 'iso1'
      })

      expect(data.match.visualized.set).toHaveBeenCalledWith({
        sampleId: 's1',
        collectionId: 'c1',
        ionId: 'i2',
        isotopeId: 'iso1'
      })
    } finally {
      flags.peakAssignment = false
    }
  })

  it('does not open a visualization when ions are only selected, not visualized', () => {
    app.current = makeApp()
    const { data } = app.current
    data.sample.focusedId = 's1'
    data.match.collection.focusedId = 'c1'
    data.match.ion.list = [{ target_ion_id: 'i1' }, { target_ion_id: 'i2' }]

    // Ions selected in the table, but no visualization was open.
    useLocation().apply({ samples: ['s1'], collection: 'c1', ions: ['i1', 'i2'] })

    expect(data.match.visualized.set).not.toHaveBeenCalled()
  })

  it('hydrates a non-match tab and leaves match to the visualization', () => {
    app.current = makeApp()
    useLocation().apply({ tab: 'batch' })
    expect(app.current.ui.tab.hydrate).toHaveBeenCalledWith('batch')

    app.current = makeApp()
    app.current.ui.tab.forgetPick = vi.fn()
    useLocation().apply({ tab: 'match' })
    expect(app.current.ui.tab.hydrate).not.toHaveBeenCalled()
    // A tab picked just before must not keep the visualization from it.
    expect(app.current.ui.tab.forgetPick).toHaveBeenCalledTimes(1)
  })
})

// The restore holds the tab store's automatic switches off until the link's
// chain settles, then ends the hold. Inside that window only the user can move
// the tab (#3456): a pick of theirs must survive the settle, and an untouched
// tab must still be the link's tab when the hold ends.
describe('useLocation.apply: tab restore while the chain settles', () => {
  const POLL_MS = 700
  const SETTLE_TIMEOUT_MS = 20000

  // A tab store that behaves like the real one where it matters here: hydrate
  // sets the tab and starts the hold, endHydrate ends it.
  const makeTab = () => {
    const tab = { active: 'raw files', hydrating: false }
    tab.hydrate = vi.fn((value) => {
      tab.hydrating = true
      tab.active = value
    })
    tab.endHydrate = vi.fn(() => {
      tab.hydrating = false
    })
    return tab
  }

  // A shared link that names a workspace, a sample, a collection and a tab.
  const LINK = { workspace: 'w1', samples: ['s1'], collection: 'c1', tab: 'sample' }

  const resolveChain = (data) => {
    data.workspace.focusedId = 'w1'
    data.sample.selectedIds = ['s1']
    data.match.collection.focusedId = 'c1'
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.useFakeTimers()
    app.current = makeApp()
    app.current.ui.tab = makeTab()
  })
  afterEach(() => vi.useRealTimers())

  it.each([
    ['opens a match', 'match'],
    ['clicks another tab', 'batch']
  ])('keeps the tab when the user %s before the chain resolves', (_, picked) => {
    const { data, ui } = app.current
    useLocation().apply(LINK)
    expect(ui.tab.active).toBe('sample')
    expect(ui.tab.hydrating).toBe(true)

    // One poll with the chain unresolved: the hold stays on.
    vi.advanceTimersByTime(POLL_MS)
    expect(ui.tab.hydrating).toBe(true)

    ui.tab.active = picked
    resolveChain(data)
    vi.advanceTimersByTime(POLL_MS)

    expect(ui.tab.active).toBe(picked)
    expect(ui.tab.endHydrate).toHaveBeenCalledTimes(1)
    expect(ui.tab.hydrating).toBe(false)
  })

  it("ends the hold on the link's tab when nobody touched it", () => {
    const { data, ui } = app.current
    useLocation().apply(LINK)
    vi.advanceTimersByTime(POLL_MS * 3)
    expect(ui.tab.hydrating).toBe(true)

    resolveChain(data)
    vi.advanceTimersByTime(POLL_MS)

    expect(ui.tab.active).toBe('sample')
    expect(ui.tab.endHydrate).toHaveBeenCalledTimes(1)
    expect(ui.tab.hydrating).toBe(false)
  })

  it('ends the hold at the timeout on a chain that never resolves, setting nothing', () => {
    const { ui } = app.current
    useLocation().apply(LINK)
    // A tab the user picks late in the window, just before the timeout.
    vi.advanceTimersByTime(SETTLE_TIMEOUT_MS - POLL_MS)
    expect(ui.tab.hydrating).toBe(true)
    ui.tab.active = 'batch'

    vi.advanceTimersByTime(POLL_MS * 2)

    expect(ui.tab.endHydrate).toHaveBeenCalledTimes(1)
    expect(ui.tab.hydrating).toBe(false)
    expect(ui.tab.active).toBe('batch')
    // The poll has stopped: nothing runs later.
    vi.advanceTimersByTime(SETTLE_TIMEOUT_MS)
    expect(ui.tab.endHydrate).toHaveBeenCalledTimes(1)
    expect(ui.tab.active).toBe('batch')
  })
})

// Opening a place from inside the app - a raw file's samples - goes there as a
// shared link does, and has its own words for a place that is not there: it
// was listed a moment ago, so it was deleted or re-processed since, rather
// than out of the reader's reach.
describe('useLocation.open', () => {
  const POLL_MS = 700
  const TARGET = {
    workspace: 'w1',
    dataset: 'd1',
    batch: 'b1',
    samples: ['s1'],
    tab: 'sample',
    destination: null
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.useFakeTimers()
    app.current = makeApp()
    app.current.ui.notification = { push: vi.fn() }
    app.current.ui.destination.active = 'raw-files'
  })
  afterEach(() => vi.useRealTimers())

  // The chain down to the batch has arrived; the batch's samples have loaded.
  const arriveAt = (data, samples) => {
    data.workspace.focusedId = 'w1'
    data.dataset.focusedId = 'd1'
    data.batch.focusedId = 'b1'
    data.sample.list = samples.map((id) => ({ sample_item_id: id }))
  }

  it('applies the location: the chain, the tab, and the batch in place of Raw files', () => {
    const { data, ui } = app.current

    useLocation().open(TARGET)

    expect(ui.destination.active).toBe(null)
    expect(data.batch.lazyFocus).toHaveBeenCalledWith({ sample_batch_id: 'b1' })
    expect(data.sample.lazySelect).toHaveBeenCalledWith(['s1'])
    expect(ui.tab.hydrate).toHaveBeenCalledWith('sample')
  })

  it('warns in its own words when the sample never arrives', () => {
    const { data, ui } = app.current
    useLocation().open(TARGET)

    // The batch loads, without the sample: deleted or re-processed since.
    arriveAt(data, ['other'])
    vi.advanceTimersByTime(POLL_MS)

    expect(ui.notification.push).toHaveBeenCalledTimes(1)
    expect(ui.notification.push).toHaveBeenCalledWith({
      type: 'open_samples',
      status: 'warning',
      message: OPEN_MESSAGE
    })
    expect(OPEN_MESSAGE).toBe('Could not open the sample; it may have been deleted or re-processed')
  })

  it('says nothing once the sample is there', () => {
    const { data, ui } = app.current
    useLocation().open(TARGET)

    arriveAt(data, ['s1'])
    data.sample.selectedIds = ['s1']
    vi.advanceTimersByTime(POLL_MS * 30)

    expect(ui.notification.push).not.toHaveBeenCalled()
  })

  // The check that words the warning is the shared link's own: a link that
  // does not resolve still says so as it did.
  it("leaves a shared link's warning as it was", () => {
    const { data, ui } = app.current
    window.history.replaceState(null, '', '/?w=w1&d=d1&b=b1&s=s1')
    try {
      useLocation().importFromUrl()
      arriveAt(data, ['other'])
      vi.advanceTimersByTime(POLL_MS)
    } finally {
      window.history.replaceState(null, '', '/')
    }

    expect(ui.notification.push).toHaveBeenCalledWith({
      type: 'shared_link',
      status: 'warning',
      message: 'Could not open the shared sample; you may not have access to it.'
    })
  })
})

// The share button copies a link to the current view. navigator.clipboard is
// missing on a page served over plain HTTP from a network address, so the copy
// has to fall back to the copy command and, when that fails too, hand the user
// the link to copy by hand - the address bar no longer shows it.
describe('useLocation.copyShareLink', () => {
  const originalExecCommand = document.execCommand

  beforeEach(() => {
    setActivePinia(createPinia())
    app.current = makeApp()
    app.current.ui.notification = { push: vi.fn() }
    app.current.data.batch.focusedId = 'b1'
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    document.execCommand = originalExecCommand
  })

  it('copies through the copy command where there is no Clipboard API', async () => {
    vi.stubGlobal('navigator', {})
    let copied
    document.execCommand = vi.fn(() => {
      copied = document.querySelector('textarea')?.value
      return true
    })

    const url = await useLocation().copyShareLink()

    expect(url).toContain('b=b1')
    expect(copied).toBe(url)
    expect(app.current.ui.notification.push).toHaveBeenCalledTimes(1)
    expect(app.current.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({ status: 'success' })
    )
  })

  it('says it failed, and shows the link, when nothing could copy it', async () => {
    vi.stubGlobal('navigator', {})
    document.execCommand = vi.fn(() => false)

    const url = await useLocation().copyShareLink()

    expect(app.current.ui.notification.push).toHaveBeenCalledTimes(1)
    const [notification] = app.current.ui.notification.push.mock.calls[0]
    expect(notification.status).toBe('warning')
    expect(notification.message).toContain(url)
  })
})
