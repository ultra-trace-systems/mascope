import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'

// The mirror follows the live stores, so the app here is reactive: a change of
// a focused id fires the store's watcher as the real stores do.
const { app, auth } = vi.hoisted(() => ({
  app: { current: null },
  auth: { user: { id: 'u1' }, login: null }
}))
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
vi.mock('@/lib/clipboard', () => ({ copyText: vi.fn(async () => true) }))

import { copyText } from '@/lib/clipboard'
import { useLocation, isNewPlace, writeEntry } from '@/lib/location'

const DEBOUNCE_MS = 300
const POLL_MS = 700

const makeStore = (overrides = {}) => ({
  focusedId: null,
  selectedIds: [],
  list: [],
  pending: false,
  focus: vi.fn(),
  unfocus: vi.fn(),
  select: vi.fn(),
  lazyFocus: vi.fn(),
  lazySelect: vi.fn(),
  ...overrides
})

const makeApp = () =>
  reactive({
    data: {
      workspace: makeStore({ focusedId: 'w1', list: [{ workspace_id: 'w1' }] }),
      dataset: makeStore({ focusedId: 'd1', list: [{ dataset_id: 'd1' }] }),
      batch: makeStore({ focusedId: 'b1', list: [{ sample_batch_id: 'b1' }] }),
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
      notification: { push: vi.fn() }
    }
  })

// Where the tab opened, with vue-router's fields as the router leaves them.
const openOn = (url, position = 1) =>
  window.history.replaceState({ position, current: url, back: null, forward: null }, '', url)

const query = () => new URLSearchParams(window.location.search)
const popTo = (url, state) => {
  window.history.replaceState(state, '', url)
  window.dispatchEvent(new PopStateEvent('popstate', { state }))
}

let store
let pushState
let replaceState

// Sign in. The mirror's first write fills the entry the tab is on; `settle`
// lets it happen before the spies start counting.
const start = ({ settle = true } = {}) => {
  store = useLocation()
  auth.login()
  if (settle) vi.advanceTimersByTime(DEBOUNCE_MS)
  pushState = vi.spyOn(window.history, 'pushState')
  replaceState = vi.spyOn(window.history, 'replaceState')
}

// Writes that changed the address (a pushed entry's `forward` mark on the
// entry it leaves does not).
const addressWrites = () => replaceState.mock.calls.filter((call) => call.length === 3)

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  app.current = makeApp()
  auth.user = { id: 'u1' }
  // A tab opened on a bare address: its first write puts the location there.
  openOn('/')
})

afterEach(() => {
  store?.$dispose()
  store = null
  vi.restoreAllMocks()
  vi.useRealTimers()
  window.history.replaceState(null, '', '/')
})

describe('the address bar follows the location', () => {
  it('rewrites the entry once, after the debounce, for another sample in place', async () => {
    app.current.data.sample.selectedIds = ['s1']
    start()

    app.current.data.sample.selectedIds = ['s2']
    await nextTick()
    app.current.data.sample.selectedIds = ['s3']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS - 1)
    expect(addressWrites()).toHaveLength(0)

    vi.advanceTimersByTime(1)
    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(1)
    expect(query().get('s')).toBe('s3')
    expect(query().get('b')).toBe('b1')
    expect(window.history.state.position).toBe(1)
  })

  it('pushes an entry for another batch', async () => {
    start()
    app.current.data.batch.focusedId = 'b2'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('b')).toBe('b2')
    expect(window.history.state).toMatchObject({
      position: 2,
      back: '/?w=w1&d=d1&b=b1&tab=batch&v=1',
      current: `/?${query()}`
    })
  })

  it('pushes an entry for a sample focused on the batch, and for closing it', async () => {
    start()
    app.current.data.sample.selectedIds = ['s1']
    app.current.ui.tab.active = 'sample'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('s')).toBe('s1')

    app.current.data.sample.selectedIds = []
    app.current.ui.tab.active = 'batch'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(2)
    expect(query().has('s')).toBe(false)
  })

  it('fills the entry the tab opened on with its first write', async () => {
    // A tab opened on a bare address restores its chain from the snapshot:
    // that lands in the entry it opened on, not in one pushed after it.
    start({ settle: false })
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(1)
    expect(query().get('b')).toBe('b1')
    expect(window.history.state.position).toBe(1)
  })

  it('keeps the hash of the address', async () => {
    openOn('/#notes')
    start()

    expect(query().get('b')).toBe('b1')
    expect(window.location.hash).toBe('#notes')
  })

  it('fills the entry again with the first write after the next sign-in', async () => {
    start()
    auth.user = null
    app.current.data.batch.focusedId = 'b2'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    // Signed in again on an entry without a location (one with a location
    // would be applied, as a shared link is).
    window.history.replaceState(window.history.state, '', '/')
    auth.user = { id: 'u2' }
    auth.login()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).not.toHaveBeenCalled()
    expect(query().get('b')).toBe('b2')
  })

  it('writes nothing when the query is unchanged', async () => {
    start()
    // A change the query does not carry (a list reloading) fires no write.
    app.current.data.batch.list = [{ sample_batch_id: 'b1' }, { sample_batch_id: 'b9' }]
    app.current.data.sample.selectedIds = ['s1']
    await nextTick()
    app.current.data.sample.selectedIds = []
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)
  })

  it('waits while a level of the chain is loading', async () => {
    start()
    app.current.data.batch.focusedId = 'b2'
    app.current.data.sample.pending = true
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS * 3)
    expect(pushState).not.toHaveBeenCalled()

    app.current.data.sample.pending = false
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('b')).toBe('b2')
  })

  it('writes nothing while signed out', async () => {
    start()
    auth.user = null
    app.current.data.batch.focusedId = null
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)
  })

  it('writes nothing before the sign-in starts it', async () => {
    store = useLocation()
    pushState = vi.spyOn(window.history, 'pushState')
    replaceState = vi.spyOn(window.history, 'replaceState')
    app.current.data.batch.focusedId = 'b2'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)
  })

  it('fills in an entry another store pushed since, keeping its mark', async () => {
    start()
    // The ledger's way back pushes an entry of its own before it focuses the
    // sample (batchLedgerReturn.js): the sample belongs in that entry.
    const mark = { level: 'sample', batchId: 'b1', sampleId: 's1' }
    window.history.pushState({ ...window.history.state, position: 2, mascopeLedger: mark }, '')
    pushState.mockClear()

    app.current.data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(query().get('s')).toBe('s1')
    expect(window.history.state).toMatchObject({ position: 2, mascopeLedger: mark })
  })

  it('leaves an entry another store pushed for the next step while the query stands', async () => {
    start()
    const mark = { level: 'batch', batchId: 'b1' }
    window.history.pushState({ ...window.history.state, position: 2, mascopeLedger: mark }, '')
    pushState.mockClear()

    // A change that comes back to where it was writes nothing ...
    app.current.data.sample.selectedIds = ['s9']
    await nextTick()
    app.current.data.sample.selectedIds = []
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    // ... and the pushed entry is still the one the next place fills.
    app.current.data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(query().get('s')).toBe('s1')
    expect(window.history.state).toMatchObject({ position: 2, mascopeLedger: mark })
  })
})

describe('a restore holds the mirror', () => {
  it('writes nothing while an applied location converges, then fills its entry once', async () => {
    start()
    const { data } = app.current
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2', samples: ['s1'] })
    expect(store.hydrating).toBe(true)

    // The chain converges level by level, a debounce apart.
    data.batch.focusedId = 'b2'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)

    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)
    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(1)
    expect(query().get('b')).toBe('b2')
    expect(query().get('s')).toBe('s1')
  })

  it('is ended by the newest apply alone', async () => {
    start()
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2' })
    vi.advanceTimersByTime(POLL_MS / 2)
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b3' })

    // The first apply's location resolves, but its hold was taken over.
    app.current.data.batch.focusedId = 'b2'
    await nextTick()
    vi.advanceTimersByTime(POLL_MS / 2)
    expect(store.hydrating).toBe(true)

    app.current.data.batch.focusedId = 'b3'
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)
    expect(query().get('b')).toBe('b3')
  })

  it('ends at the verify budget on a chain that never resolves', async () => {
    start()
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'gone' })
    vi.advanceTimersByTime(20000 - 1)
    expect(store.hydrating).toBe(true)

    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)
    // The address says where the chain stopped, in the same entry.
    expect(query().get('b')).toBe('b1')
    expect(pushState).not.toHaveBeenCalled()
  })

  it('keeps a shared link in the address bar', async () => {
    const link = '/?w=w1&d=d1&b=b1&s=s1&tab=sample&v=1'
    openOn(link)
    app.current.data.sample.list = [{ sample_item_id: 's1' }]
    start()
    expect(window.location.search).toBe('?w=w1&d=d1&b=b1&s=s1&tab=sample&v=1')

    app.current.data.sample.selectedIds = ['s1']
    app.current.ui.tab.active = 'sample'
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)

    expect(store.hydrating).toBe(false)
    expect(`${window.location.pathname}${window.location.search}`).toBe(link)
    expect(pushState).not.toHaveBeenCalled()

    // The link's entry is a place of its own: another batch is a step after it.
    app.current.data.batch.focusedId = 'b2'
    app.current.data.sample.selectedIds = []
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(window.history.state.back).toBe(link)
  })
})

describe('Back and Forward', () => {
  it("apply the entry's location once", async () => {
    start()
    const { data } = app.current
    data.sample.selectedIds = ['s1']
    data.sample.list = [{ sample_item_id: 's1' }]
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)

    // Back onto the batch the sample was opened on.
    popTo('/?w=w1&d=d1&b=b1&tab=batch&v=1', { position: 1 })

    expect(data.sample.unfocus).toHaveBeenCalledTimes(1)
    expect(data.batch.focus).toHaveBeenCalledWith({ sample_batch_id: 'b1' })
    expect(store.hydrating).toBe(true)

    // The stores converge; the entry already says so, so nothing is written.
    data.sample.selectedIds = []
    await nextTick()
    replaceState.mockClear()
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)
    expect(addressWrites()).toHaveLength(0)
    expect(pushState).toHaveBeenCalledTimes(1)
  })

  it('leave the next place a step of its own', async () => {
    start()
    const { data } = app.current
    data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(window.history.state.position).toBe(2)

    // Back: the stores follow the entry, the hold ends with nothing to write.
    popTo('/?w=w1&d=d1&b=b1&tab=batch&v=1', { position: 1 })
    data.sample.selectedIds = []
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)

    // Another sample opened from there is a new step after the batch.
    data.sample.selectedIds = ['s2']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(2)
    expect(window.history.state.position).toBe(2)
    expect(query().get('s')).toBe('s2')
  })

  it('apply nothing when the stores are there already', () => {
    start()
    popTo('/?w=w1&d=d1&b=b1&tab=batch&v=1', { position: 1 })

    expect(app.current.data.batch.focus).not.toHaveBeenCalled()
    expect(app.current.data.sample.unfocus).not.toHaveBeenCalled()
    expect(store.hydrating).toBe(false)
  })

  it('drop a write still waiting for the entry left behind', async () => {
    start()
    app.current.data.sample.selectedIds = ['s1']
    await nextTick()
    // Back onto the entry from before the app wrote any: nothing to apply,
    // and the sample click is not written over it.
    popTo('/', { position: 0 })
    replaceState.mockClear()
    vi.advanceTimersByTime(DEBOUNCE_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)
    expect(window.location.search).toBe('')
  })

  it('leave an entry without a location alone', () => {
    start()
    popTo('/', { position: 0 })

    expect(app.current.data.batch.unfocus).not.toHaveBeenCalled()
    expect(store.hydrating).toBe(false)
  })

  it('are not followed before the sign-in', () => {
    store = useLocation()
    popTo('/?w=w1&d=d1&b=b2&v=1', { position: 0 })

    expect(app.current.data.batch.focus).not.toHaveBeenCalled()
    expect(app.current.data.batch.lazyFocus).not.toHaveBeenCalled()
  })
})

describe('Share link', () => {
  it('copies the address bar when it carries the location', async () => {
    start()
    window.history.replaceState(window.history.state, '', '/?w=w1&d=d1&b=b1&tab=batch&v=1#x')

    const url = await store.copyShareLink()

    expect(url).toBe(window.location.href)
    expect(url.endsWith('#x')).toBe(true)
    expect(copyText).toHaveBeenCalledWith(url)
  })

  it('builds the link while the address bar lags the stores', async () => {
    start()
    app.current.data.batch.focusedId = 'b2'
    window.history.replaceState(window.history.state, '', '/?w=w1&d=d1&b=b1&tab=batch&v=1#x')

    const url = await store.copyShareLink()

    expect(url).toBe(store.shareUrl())
    expect(new URL(url).searchParams.get('b')).toBe('b2')
    expect(url.endsWith('#x')).toBe(false)
  })
})

describe('isNewPlace', () => {
  const batch = { workspace: 'w1', dataset: 'd1', batch: 'b1' }

  it('is a new place for another batch, or a level deeper or shallower', () => {
    expect(isNewPlace(batch, { ...batch, batch: 'b2' })).toBe(true)
    expect(isNewPlace(batch, { ...batch, batch: null })).toBe(true)
    expect(isNewPlace(batch, { ...batch, samples: ['s1'] })).toBe(true)
    expect(isNewPlace({ ...batch, samples: ['s1'] }, batch)).toBe(true)
    expect(
      isNewPlace({ ...batch, samples: ['s1'] }, { ...batch, samples: ['s1'], peak: 'p1' })
    ).toBe(true)
  })

  it('is the same place for another sample, tab, or a level above the batch', () => {
    expect(isNewPlace({ ...batch, samples: ['s1'] }, { ...batch, samples: ['s2'] })).toBe(false)
    expect(isNewPlace({ ...batch, tab: 'batch' }, { ...batch, tab: 'raw files' })).toBe(false)
    expect(isNewPlace({ workspace: 'w1' }, { workspace: 'w1', dataset: 'd1' })).toBe(false)
    expect(isNewPlace({ workspace: 'w1' }, { workspace: 'w2' })).toBe(false)
  })

  it('is no new place when nothing was shown before', () => {
    expect(isNewPlace(null, batch)).toBe(false)
  })
})

describe('writeEntry', () => {
  it("continues vue-router's bookkeeping on a push", () => {
    openOn('/?b=b1', 4)
    const replace = vi.spyOn(window.history, 'replaceState')
    writeEntry('/?b=b2', { push: true })

    // The entry left behind points forward to the new one, as the router's.
    expect(replace).toHaveBeenCalledWith(
      { position: 4, current: '/?b=b1', back: null, forward: '/?b=b2' },
      ''
    )
    expect(window.location.search).toBe('?b=b2')
    expect(window.history.state).toEqual({
      back: '/?b=b1',
      current: '/?b=b2',
      forward: null,
      replaced: false,
      scroll: null,
      position: 5
    })
  })

  it('keeps every field of the entry it rewrites', () => {
    window.history.replaceState(
      { position: 3, current: '/?b=b1', mascopeLedger: { x: 1 } },
      '',
      '/?b=b1'
    )
    writeEntry('/?b=b1&s=s1')

    expect(window.location.search).toBe('?b=b1&s=s1')
    expect(window.history.state).toEqual({
      position: 3,
      current: '/?b=b1&s=s1',
      mascopeLedger: { x: 1 }
    })
  })
})
