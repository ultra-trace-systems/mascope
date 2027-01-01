import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'

// The mirror follows the live stores, so the app here is reactive: a change of
// a focused id fires the store's watcher as the real stores do.
// The signed-in user is reactive too: the mirror stops at a sign-out.
const { app, auth } = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return { app: { current: null }, auth: reactive({ user: { id: 'u1' }, login: null }) }
})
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
// Without the peak-assignment feature, as a default deployment: no batch peak
// card rides in the address (mirror-stores.spec.js has it on).
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))

import { copyText } from '@/lib/clipboard'
import { useLocation, isNewPlace, loadedPart, writeEntry } from '@/lib/location'
import {
  HISTORY_KEY,
  useBatchLedgerReturn
} from '@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js'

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
      // The scope's window (stores/ui/scope.js): none, the whole batch.
      scope: { active: null, apply: vi.fn() },
      // The sidebar's destination store, as stores/ui/destination.js has it.
      destination: {
        active: null,
        go(destination) {
          this.active = destination ?? null
        }
      },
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

  // The finder is a place, and narrowing its filter is a click in it: Back
  // leaves the finder in one step, however many chips it took.
  it('pushes an entry for the finder, and rewrites it as its filter changes', async () => {
    app.current.data.finder = { filter: { v: 1 } }
    start()

    app.current.ui.destination.active = 'find-samples'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('to')).toBe('find-samples')
    expect(query().get('f')).toBeNull()

    app.current.data.finder.filter = { v: 1, polarity: ['+'] }
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('f')).toBe('{"v":1,"polarity":["+"]}')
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
      back: '/?w=w1&d=d1&b=b1&tab=batch&v=3',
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

  it('pushes a sample opened and closed with a collection and its ions selected', async () => {
    const { data } = app.current
    data.match.collection.focusedId = 'c1'
    data.match.ion.selectedIds = ['i1', 'i2']
    start()
    expect(query().get('c')).toBe('c1')

    data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('s')).toBe('s1')

    // The ion selection is no step of its own.
    data.match.ion.selectedIds = []
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    data.match.ion.selectedIds = ['i1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)

    data.sample.selectedIds = []
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(2)
    expect(query().has('s')).toBe(false)
    expect(query().get('c')).toBe('c1')
  })

  it('pushes an entry for a match collection selected, and Back closes it alone', async () => {
    const { data } = app.current
    start()
    data.match.collection.focusedId = 'c1'
    data.match.collection.list = [{ target_collection_id: 'c1' }]
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('c')).toBe('c1')

    window.history.back()
    expect(query().get('b')).toBe('b1')
    expect(query().has('c')).toBe(false)
    expect(data.match.collection.unfocus).toHaveBeenCalledTimes(1)
    expect(data.batch.unfocus).not.toHaveBeenCalled()
  })

  it('pushes an entry for another dataset or workspace, with no batch open', async () => {
    const { data } = app.current
    data.batch.focusedId = null
    start()

    data.dataset.focusedId = 'd2'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('d')).toBe('d2')

    data.workspace.focusedId = 'w2'
    data.dataset.focusedId = null
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(2)

    // Back stays in the app, on the dataset before.
    window.history.back()
    expect(query().get('w')).toBe('w1')
    expect(query().get('d')).toBe('d2')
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

  it('writes the levels loaded so far, and fills the entry in as the rest land', async () => {
    const { data } = app.current
    data.sample.selectedIds = ['s1']
    data.match.collection.focusedId = 'c1'
    start()

    // Another batch: its samples load, and the store still holds b1's.
    data.batch.focusedId = 'b2'
    data.sample.pending = true
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('b')).toBe('b2')
    expect(query().has('s')).toBe(false)
    expect(query().has('c')).toBe(false)

    // They land with no sample open and the collection gone: the same entry.
    data.sample.selectedIds = []
    data.match.collection.focusedId = 'c2'
    data.sample.pending = false
    await nextTick()
    vi.advanceTimersByTime(0)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('c')).toBe('c2')
    expect(window.history.state.position).toBe(2)

    // And the next place is a step again.
    data.sample.selectedIds = ['s3']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(2)
    expect(query().get('s')).toBe('s3')
  })

  it('writes a level as soon as it has loaded, before a click can follow it', async () => {
    const { data } = app.current
    start()
    data.batch.focusedId = 'b2'
    data.sample.pending = true
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)

    data.sample.pending = false
    await nextTick()
    vi.advanceTimersByTime(0)
    // A sample opened right after: a step from b2, not a part of it.
    data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(2)
  })

  it('takes the location out of the address at a sign-out, and writes nothing after', async () => {
    start()
    expect(query().get('b')).toBe('b1')
    window.history.replaceState(window.history.state, '', `${window.location.search}#x`)
    auth.user = null
    await nextTick()
    expect(window.location.search).toBe('')
    expect(window.location.hash).toBe('#x')
    expect(pushState).not.toHaveBeenCalled()

    replaceState.mockClear()
    app.current.data.batch.focusedId = 'b2'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)
  })

  it('leaves no location for the next sign-in in the tab to open as a shared link', async () => {
    start()
    const { data } = app.current
    data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(query().get('s')).toBe('s1')

    auth.user = null
    await nextTick()
    // Another account signs in on the sign-in screen the tab kept, its stores
    // on a place of their own.
    data.batch.focusedId = 'b7'
    data.sample.selectedIds = []
    auth.user = { id: 'u2' }
    auth.login()
    vi.advanceTimersByTime(POLL_MS * 3)

    expect(store.hydrating).toBe(false)
    expect(data.batch.focus).not.toHaveBeenCalled()
    expect(data.batch.lazyFocus).not.toHaveBeenCalled()
    expect(app.current.ui.notification.push).not.toHaveBeenCalled()
    expect(query().get('b')).toBe('b7')
  })

  it('follows no Back or Forward while signed out', async () => {
    start()
    auth.user = null
    await nextTick()
    popTo('/?w=w1&d=d1&b=b2&v=1', { position: 0 })

    expect(app.current.data.batch.focus).not.toHaveBeenCalled()
    expect(app.current.data.batch.lazyFocus).not.toHaveBeenCalled()
    expect(store.hydrating).toBe(false)
  })

  it('leaves the next sign-in to fill its entry, whatever a hold from before does', async () => {
    start()
    const { data } = app.current
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2', samples: ['s1'] })
    data.batch.focusedId = 'b2'
    data.sample.pending = true
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)

    // Signed out and in again on another batch, the hold's next poll due
    // before the new sign-in's first write: the old hold would read the new
    // batch as the reader leaving its location, and make that write a push.
    vi.advanceTimersByTime(POLL_MS - DEBOUNCE_MS + 50)
    auth.user = null
    await nextTick()
    data.batch.focusedId = 'b3'
    data.sample.pending = false
    auth.user = { id: 'u2' }
    auth.login()
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)

    expect(pushState).not.toHaveBeenCalled()
    expect(query().get('b')).toBe('b3')
  })

  it('ends a hold still running at a sign-out', async () => {
    start()
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2' })
    expect(store.hydrating).toBe(true)
    auth.user = null
    await nextTick()
    expect(store.hydrating).toBe(false)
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
    data.sample.pending = true
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(0)

    // It gets there: the hold ends at once, and the entry is filled.
    data.sample.selectedIds = ['s1']
    data.sample.pending = false
    await nextTick()
    expect(store.hydrating).toBe(false)
    expect(pushState).not.toHaveBeenCalled()
    expect(addressWrites()).toHaveLength(1)
    expect(query().get('b')).toBe('b2')
    expect(query().get('s')).toBe('s1')

    vi.advanceTimersByTime(POLL_MS * 3)
    expect(addressWrites()).toHaveLength(1)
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

  it('ends once the chain stops short of the location, filling its entry', async () => {
    start()
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'gone' })
    // Nothing loading at the first poll: it may be about to start.
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(true)
    // Nor at the second: the chain got as far as it will.
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)
    expect(query().get('b')).toBe('b1')
    expect(pushState).not.toHaveBeenCalled()
  })

  it('holds while a level loads, however long, and starts counting again after', async () => {
    start()
    const { data } = app.current
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2' })
    vi.advanceTimersByTime(POLL_MS)
    data.batch.pending = true
    vi.advanceTimersByTime(POLL_MS * 5)
    expect(store.hydrating).toBe(true)
    data.batch.pending = false
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(true)
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)
  })

  it('pushes the place the reader went to while a restore converged', async () => {
    start()
    const { data } = app.current
    data.sample.selectedIds = ['s1']
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)

    // Back onto batch b2 with a sample, the samples still loading.
    const b2 = '/?w=w1&d=d1&b=b2&s=s9&tab=sample&v=1'
    popTo(b2, { position: 1, current: b2 })
    data.batch.focusedId = 'b2'
    data.sample.selectedIds = []
    data.sample.pending = true
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(true)

    // The reader opens batch b3 before the sample arrives.
    data.batch.focusedId = 'b3'
    data.sample.pending = false
    await nextTick()
    vi.advanceTimersByTime(POLL_MS)
    expect(store.hydrating).toBe(false)

    // b2's entry keeps its address, and b3 is the step after it.
    expect(pushState).toHaveBeenCalledTimes(2)
    expect(query().get('b')).toBe('b3')
    expect(window.history.state).toMatchObject({ position: 2, back: b2 })
  })

  it('ends at the verify budget on a chain that never resolves', async () => {
    start()
    app.current.data.sample.pending = true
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
    const link = '/?w=w1&d=d1&b=b1&s=s1&tab=sample&v=3'
    openOn(link)
    app.current.data.sample.list = [{ sample_item_id: 's1' }]
    start()
    expect(window.location.search).toBe('?w=w1&d=d1&b=b1&s=s1&tab=sample&v=3')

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

// The reader goes on before a restore got there: the entry gone back to
// keeps its address, and the next place is a step after it.
describe('moving on while a restore converges', () => {
  // Back onto an entry for b1 whose samples are still loading.
  const backOnto = async (url) => {
    const { data } = app.current
    popTo(url, { position: 1 })
    data.batch.focusedId = 'b1'
    data.sample.pending = true
    await nextTick()
  }

  it('sees the reader leave at once, before the first poll', async () => {
    start()
    const { data } = app.current
    await backOnto('/?w=w1&d=d1&b=b1&s=s1&tab=sample&v=1')
    expect(store.hydrating).toBe(true)

    // Another batch, 100 ms after the Back.
    vi.advanceTimersByTime(100)
    data.batch.focusedId = 'b3'
    await nextTick()
    expect(store.hydrating).toBe(false)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(window.history.state.position).toBe(2)
    expect(query().get('b')).toBe('b3')
    // What the restore had queued is dropped, and so is its tab hold.
    expect(data.sample.lazySelect).toHaveBeenLastCalledWith(null)
    expect(app.current.ui.tab.endHydrate).toHaveBeenCalledTimes(1)
  })

  it('sees a sample opened where the entry had none, while lower levels load', async () => {
    start()
    const { data } = app.current
    data.match.collection.focusedId = 'c1'
    data.match.ion.pending = true
    popTo('/?w=w1&d=d1&b=b1&c=c1&i=i1&tab=batch&v=1', { position: 1 })
    await nextTick()
    expect(store.hydrating).toBe(true)

    data.sample.selectedIds = ['s1']
    data.peak.pending = true
    await nextTick()
    expect(store.hydrating).toBe(false)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('s')).toBe('s1')
  })

  it('pushes the next place after a hold that ended while lower levels load', async () => {
    start()
    const { data } = app.current
    await backOnto('/?w=w1&d=d1&b=b1&s=s1&tab=sample&v=1')

    // The samples land, the sample's peaks load: the entry is filled at once.
    data.sample.selectedIds = ['s1']
    data.sample.pending = false
    data.peak.pending = true
    await nextTick()
    expect(store.hydrating).toBe(false)
    expect(pushState).not.toHaveBeenCalled()

    data.batch.focusedId = 'b3'
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(query().get('b')).toBe('b3')
  })

  it('reads no level as reached while a level above it loads', async () => {
    start()
    const { data } = app.current
    // c1 is focused from before; the entry wants it under s1, which loads.
    data.match.collection.focusedId = 'c1'
    popTo('/?w=w1&d=d1&b=b1&s=s1&c=c1&tab=sample&v=1', { position: 1 })
    data.sample.pending = true
    await nextTick()

    // s1 lands, and c1 with it is gone: the chain stopped short, the reader
    // went nowhere.
    data.sample.selectedIds = ['s1']
    data.match.collection.focusedId = null
    data.sample.pending = false
    await nextTick()
    expect(store.hydrating).toBe(true)
    vi.advanceTimersByTime(POLL_MS * 2)
    expect(store.hydrating).toBe(false)
    expect(pushState).not.toHaveBeenCalled()
    expect(query().get('s')).toBe('s1')
    expect(query().has('c')).toBe(false)
  })

  it('applies a second Back while the first converges, though the stores match it', async () => {
    start()
    const { data } = app.current
    // Back onto b1 with s1: s1 is not loaded yet, so it is queued.
    popTo('/?w=w1&d=d1&b=b1&s=s1&tab=batch&v=1', { position: 1 })
    expect(data.sample.lazySelect).toHaveBeenLastCalledWith(['s1'])

    // Back again, onto b1 with no sample: the stores show that already.
    popTo('/?w=w1&d=d1&b=b1&tab=batch&v=1', { position: 0 })
    expect(data.sample.lazySelect).toHaveBeenLastCalledWith(null)
    expect(data.sample.unfocus).toHaveBeenCalled()
  })

  it("ends the older apply's tab hold when a newer one has no tab to restore", () => {
    start()
    const { tab } = app.current.ui
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2', tab: 'sample' })
    expect(tab.hydrate).toHaveBeenCalledWith('sample')
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b2', tab: 'match' })
    expect(tab.endHydrate).toHaveBeenCalledTimes(1)

    // A third, with a tab: the first's poll, still running, ends nothing.
    store.apply({ workspace: 'w1', dataset: 'd1', batch: 'b3', tab: 'batch' })
    app.current.data.batch.focusedId = 'b2'
    vi.advanceTimersByTime(POLL_MS * 2)
    expect(tab.endHydrate).toHaveBeenCalledTimes(1)
  })
})

describe('Back onto the Batch peaks ledger', () => {
  // The ledger store beside the location store, made after it as the pane's
  // is after App.vue's, on one app whose sample focus both read.
  const withLedger = () => {
    const { data } = app.current
    const samples = [{ sample_item_id: 's1' }]
    Object.assign(data.sample, {
      list: samples,
      focusedId: null,
      focus: vi.fn((s) => {
        data.sample.focusedId = s.sample_item_id
        data.sample.selectedIds = [s.sample_item_id]
      }),
      unfocus: vi.fn(() => {
        data.sample.focusedId = null
        data.sample.selectedIds = []
      }),
      select: vi.fn((...records) => {
        data.sample.selectedIds = records.map((r) => r.sample_item_id)
        data.sample.focusedId = records.length === 1 ? records[0].sample_item_id : null
      })
    })
    data.batchPeak = { list: [{ batch_peak_id: 'bp-1' }] }
    start()
    return useBatchLedgerReturn()
  }

  it('reveals the row the reader left from, through both stores', async () => {
    const ledger = withLedger()
    const { data } = app.current

    // A row of the batch ledger opens its sample: the ledger pushes the
    // sample's entry, the mirror fills it.
    ledger.leaveFromRow('bp-1', 's1')
    data.sample.focus({ sample_item_id: 's1' })
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(query().get('s')).toBe('s1')
    const batchState = { ...window.history.state, position: 1 }
    batchState[HISTORY_KEY] = { level: 'batch', batchId: 'b1', batchPeakId: 'bp-1' }

    // Back onto the batch ledger's entry: the location's handler runs first
    // and closes the sample; the ledger's still reveals the row.
    popTo('/?w=w1&d=d1&b=b1&tab=batch&v=1', batchState)
    expect(data.sample.focusedId).toBe(null)
    expect(data.sample.unfocus).toHaveBeenCalledTimes(1)
    expect(ledger.reveal).toBe('bp-1')
    ledger.$dispose()
  })

  it('opens the sample the address names, not the one its mark kept', async () => {
    const ledger = withLedger()
    const { data } = app.current
    data.sample.list = [{ sample_item_id: 's1' }, { sample_item_id: 's2' }]

    // s1 from a row, then s2 from the sample table: the mirror rewrites the
    // sample's entry, whose mark still names s1.
    ledger.leaveFromRow('bp-1', 's1')
    data.sample.focus({ sample_item_id: 's1' })
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    data.sample.focus({ sample_item_id: 's2' })
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    expect(query().get('s')).toBe('s2')
    expect(window.history.state[HISTORY_KEY]).toMatchObject({ sampleId: 's1' })

    // Closed, then Back onto that entry: both handlers run, the ledger's last.
    data.sample.unfocus()
    await nextTick()
    vi.advanceTimersByTime(DEBOUNCE_MS)
    window.history.back()
    expect(query().get('s')).toBe('s2')
    expect(data.sample.focusedId).toBe('s2')
    expect(ledger.origin).toBe(null)
    ledger.$dispose()
  })
})

describe('Share link', () => {
  it('copies the address bar when it carries the location', async () => {
    start()
    window.history.replaceState(window.history.state, '', '/?w=w1&d=d1&b=b1&tab=batch&v=3#x')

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

  // A focused match collection with its ions selected: loaded at batch level,
  // so on the batch with or without a sample open.
  const matched = { ...batch, collection: 'c1', ions: ['i1', 'i2'] }

  it('is a new place for another batch, or samples opened or closed on it', () => {
    expect(isNewPlace(batch, { ...batch, batch: 'b2' })).toBe(true)
    expect(isNewPlace(batch, { ...batch, batch: null })).toBe(true)
    expect(isNewPlace(batch, { ...batch, samples: ['s1'] })).toBe(true)
    expect(isNewPlace({ ...batch, samples: ['s1'] }, batch)).toBe(true)
  })

  it('is no new place for a window brushed, moved or cleared on the batch', () => {
    const window = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }
    expect(isNewPlace(batch, { ...batch, window })).toBe(false)
    expect(isNewPlace({ ...batch, window }, batch)).toBe(false)
  })

  it('is no new place for another filter in the finder', () => {
    const finder = { ...batch, destination: 'find-samples' }
    const filter = { v: 1, polarity: ['+'] }
    expect(isNewPlace(finder, { ...finder, filter })).toBe(false)
    expect(isNewPlace({ ...finder, filter }, finder)).toBe(false)
  })

  it('is a new place for another workspace or dataset', () => {
    expect(isNewPlace({ workspace: 'w1' }, { workspace: 'w2' })).toBe(true)
    expect(isNewPlace({ workspace: 'w1' }, { workspace: 'w1', dataset: 'd1' })).toBe(true)
    expect(isNewPlace({ ...batch, dataset: 'd2', batch: null }, batch)).toBe(true)
  })

  it('is a new place for a collection opened, closed or swapped', () => {
    expect(isNewPlace(batch, matched)).toBe(true)
    expect(isNewPlace(matched, batch)).toBe(true)
    expect(isNewPlace(matched, { ...matched, collection: 'c2', ions: [] })).toBe(true)
    const sample = { ...matched, samples: ['s1'] }
    expect(isNewPlace(sample, { ...sample, collection: 'c2' })).toBe(true)
  })

  it('reads samples opened or closed under a collection and its ions', () => {
    expect(isNewPlace(matched, { ...matched, samples: ['s1'] })).toBe(true)
    expect(isNewPlace({ ...matched, samples: ['s1'] }, matched)).toBe(true)
    expect(isNewPlace({ ...matched, peak: 'p1' }, { ...matched, samples: ['s1'] })).toBe(true)
  })

  it('is a new place for another peak in place of the focused one, in the same samples', () => {
    const sample = { ...batch, samples: ['s1'] }
    expect(isNewPlace({ ...sample, peak: 'p1' }, { ...sample, peak: 'p2' })).toBe(true)
    const two = { ...batch, samples: ['s1', 's2'] }
    expect(isNewPlace({ ...two, peak: 'p1' }, { ...two, peak: 'p2' })).toBe(true)
  })

  it('is the same place for another sample with another peak', () => {
    // The focus follow carries the peak into the sample switched to.
    expect(
      isNewPlace(
        { ...batch, samples: ['s1'], peak: 'p1' },
        { ...batch, samples: ['s2'], peak: 'p2' }
      )
    ).toBe(false)
    expect(
      isNewPlace(
        { ...batch, samples: ['s1'], peak: 'p1' },
        { ...batch, samples: ['s1', 's2'], peak: 'p2' }
      )
    ).toBe(false)
    expect(
      isNewPlace(
        { ...batch, samples: ['s1', 's2'], peak: 'p1' },
        { ...batch, samples: ['s2', 's1'], peak: 'p2' }
      )
    ).toBe(false)
  })

  it('is the same place for the first peak, a peak cleared or the ion selection', () => {
    const sample = { ...batch, samples: ['s1'] }
    expect(isNewPlace(sample, { ...sample, peak: 'p1' })).toBe(false)
    expect(isNewPlace({ ...sample, peak: 'p1' }, sample)).toBe(false)
    expect(isNewPlace({ ...sample, peak: 'p1' }, { ...sample, peak: 'p1' })).toBe(false)
    expect(isNewPlace(batch, { ...batch, ions: ['i1'] })).toBe(false)
    expect(isNewPlace({ ...matched, ions: [] }, matched)).toBe(false)
  })

  it('is the same place for another sample or tab', () => {
    expect(isNewPlace({ ...batch, samples: ['s1'] }, { ...batch, samples: ['s2'] })).toBe(false)
    expect(isNewPlace({ ...batch, tab: 'batch' }, { ...batch, tab: 'sample' })).toBe(false)
  })

  // Raw files and Recent take the main area in place of the batch: Back from
  // either goes back to the batch, and Back from the batch to where it was.
  it("is a new place for another of the sidebar's destinations", () => {
    expect(isNewPlace(batch, { ...batch, destination: 'raw-files' })).toBe(true)
    expect(isNewPlace({ ...batch, destination: 'raw-files' }, batch)).toBe(true)
    expect(
      isNewPlace({ ...batch, destination: 'raw-files' }, { ...batch, destination: 'recent' })
    ).toBe(true)
    // A destination is set at once: no level still loading hides it.
    expect(isNewPlace(batch, { ...batch, destination: 'recent' }, { depth: 0 })).toBe(true)
    expect(
      isNewPlace({ ...batch, destination: 'recent' }, { ...batch, destination: 'recent' })
    ).toBe(false)
  })

  it('reads only the levels above the depth it is given', () => {
    // The collection still loading: what it held was the place being left.
    expect(isNewPlace(matched, { ...batch, samples: ['s1'] }, { depth: 4 })).toBe(true)
    expect(
      isNewPlace({ ...matched, samples: ['s1'] }, { ...batch, samples: ['s1'] }, { depth: 4 })
    ).toBe(false)
    // The samples still loading after another batch: the batch decides.
    expect(isNewPlace({ ...batch, samples: ['s1'] }, { ...batch, batch: 'b2' }, { depth: 3 })).toBe(
      true
    )
    expect(isNewPlace(batch, { ...batch, samples: ['s1'] }, { depth: 3 })).toBe(false)
    // The peaks still loading: the peak held was the sample's being left.
    const sample = { ...batch, samples: ['s1'] }
    expect(isNewPlace({ ...sample, peak: 'p1' }, { ...sample, peak: 'p2' }, { depth: 4 })).toBe(
      false
    )
  })

  it('is no new place when nothing was shown before', () => {
    expect(isNewPlace(null, batch)).toBe(false)
  })

  it("is a new place for another batch peak's card in place of the open one", () => {
    expect(isNewPlace({ ...batch, batchPeak: 'bp1' }, { ...batch, batchPeak: 'bp2' })).toBe(true)
    const sample = { ...batch, samples: ['s1'] }
    expect(isNewPlace({ ...sample, batchPeak: 'bp1' }, { ...sample, batchPeak: 'bp2' })).toBe(true)
  })

  it('is the same place for the first card opened, or the card closed', () => {
    expect(isNewPlace(batch, { ...batch, batchPeak: 'bp1' })).toBe(false)
    expect(isNewPlace({ ...batch, batchPeak: 'bp1' }, batch)).toBe(false)
    expect(isNewPlace({ ...batch, batchPeak: 'bp1' }, { ...batch, batchPeak: 'bp1' })).toBe(false)
  })

  it('reads another card only in the same samples, with the batch loaded', () => {
    // Another sample in place carries the card along: the samples decide.
    expect(
      isNewPlace(
        { ...batch, samples: ['s1'], batchPeak: 'bp1' },
        { ...batch, samples: ['s2'], batchPeak: 'bp2' }
      )
    ).toBe(false)
    // The batch still loading: the card held was the batch's being left.
    expect(
      isNewPlace({ ...batch, batchPeak: 'bp1' }, { ...batch, batchPeak: 'bp2' }, { depth: 2 })
    ).toBe(false)
    expect(
      isNewPlace({ ...batch, batchPeak: 'bp1' }, { ...batch, batchPeak: 'bp2' }, { depth: 3 })
    ).toBe(true)
  })
})

describe('loadedPart', () => {
  const full = {
    workspace: 'w1',
    dataset: 'd1',
    batch: 'b1',
    samples: ['s1'],
    peak: 'p1',
    collection: 'c1',
    ions: ['i1'],
    visualizedIon: 'i1',
    isotope: 'iso1',
    tab: 'match'
  }

  it('empties the levels from the depth down, and the visualization with them', () => {
    expect(loadedPart(full, 3)).toMatchObject({
      batch: 'b1',
      samples: [],
      peak: null,
      collection: null,
      ions: [],
      visualizedIon: null,
      isotope: null,
      tab: 'match'
    })
    expect(loadedPart(full, 6)).toMatchObject({ collection: 'c1', ions: [], visualizedIon: null })
  })

  it('keeps the whole location when nothing loads', () => {
    expect(loadedPart(full, 7)).toMatchObject(full)
  })

  // The window is a span of the batch: written with it, left out while the
  // batch is the level still loading, as it belongs to the place being left.
  it('keeps the window with its batch, and cuts it with the batch', () => {
    const window = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }
    expect(loadedPart({ ...full, window }, 3).window).toEqual(window)
    expect(loadedPart({ ...full, window }, 2).window).toBeNull()
  })

  it("cuts the batch peak's card with the batch level, and only with it", () => {
    const carded = { ...full, batchPeak: 'bp1' }
    expect(loadedPart(carded, 7).batchPeak).toBe('bp1')
    expect(loadedPart(carded, 3).batchPeak).toBe('bp1')
    expect(loadedPart(carded, 2)).toMatchObject({ batch: null, batchPeak: null })
    expect(loadedPart(carded, 0).batchPeak).toBeNull()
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
