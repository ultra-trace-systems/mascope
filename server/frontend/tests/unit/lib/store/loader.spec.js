import { describe, it, expect, beforeEach, vi } from 'vitest'
import { ref, shallowRef, nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// selection.js reaches the socket API through its `subscribe` option, which
// these tests do not exercise; a stub keeps the import graph happy.
vi.mock('@/api', () => ({
  api: {
    socket: { addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

import { useLoader } from '@/lib/store/loader'
import { useSelection } from '@/lib/store/selection'

const silentLogger = { debug: vi.fn(), log: vi.fn(), warn: vi.fn(), error: vi.fn() }

/**
 * Build a loader over the given fetch method, mirroring how useData wires it.
 */
const makeLoader = (method, { deps = null, selection = null } = {}) => {
  const refs = {
    records: shallowRef([]),
    pending: ref(false),
    error: ref(null),
    selection,
    detailed: null
  }
  const loader = useLoader('test', 'test_id', method, refs, { deps, read: null }, silentLogger)
  return { ...refs, ...loader }
}

describe('useLoader sync', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('clears pending after a successful sync', async () => {
    const store = makeLoader(async () => [{ test_id: 'a' }])

    await store.load('initialization')

    expect(store.pending.value).toBe(false)
    expect(store.error.value).toBeNull()
    expect(store.records.value).toHaveLength(1)
  })

  // The regression this file exists for: a rejected fetch used to abort sync()
  // before the flag was cleared, leaving every consuming pane rendering its
  // spinner for the rest of the session, with only a toast to explain it.
  it('clears pending when the fetch rejects, so the pane cannot latch its spinner', async () => {
    const store = makeLoader(async () => {
      throw new Error('request failed')
    })

    await store.load('initialization')

    expect(store.pending.value).toBe(false)
  })

  it('records the failure instead of rethrowing it', async () => {
    const failure = new Error('503 Service Unavailable')
    const store = makeLoader(async () => {
      throw failure
    })

    // Must not reject: the callers are watchers and lifecycle hooks that cannot catch.
    await expect(store.load('initialization')).resolves.toEqual({
      ok: false,
      error: failure,
      superseded: false
    })
    expect(store.error.value).toBe(failure)
  })

  // A caller that needs its own outcome must not read the shared `error` ref,
  // which any concurrent sync clears or fills in.
  it('reports its own outcome to the caller', async () => {
    const store = makeLoader(async () => [{ test_id: 'a' }])

    await expect(store.load('initialization')).resolves.toEqual({
      ok: true,
      error: null,
      superseded: false
    })
  })

  // Clearing the rows here would drive refocus() against an empty list, unfocus
  // the selection and delete its persisted state - so a transient 500 would cost
  // the user their place, and cascade into every child store. Stale rows are
  // truthful where an empty list would read as "this sample has none".
  it('keeps the rows on failure so the selection survives', async () => {
    let shouldFail = false
    const store = makeLoader(async () => {
      if (shouldFail) throw new Error('boom')
      return [{ test_id: 'a' }, { test_id: 'b' }]
    })

    await store.load('initialization')
    expect(store.records.value).toHaveLength(2)

    shouldFail = true
    await store.load('dependencies')

    expect(store.records.value).toHaveLength(2)
    expect(store.error.value).toBeInstanceOf(Error)
    expect(store.pending.value).toBe(false)
  })

  it('keeps a persisted selection across a failed sync', async () => {
    localStorage.clear()
    const records = shallowRef([])
    const selection = useSelection('test', 'test_id', () => records.value, { persist: true })

    let shouldFail = false
    const refs = {
      records,
      pending: ref(false),
      error: ref(null),
      selection,
      detailed: null
    }
    const loader = useLoader(
      'test',
      'test_id',
      async () => {
        if (shouldFail) throw new Error('boom')
        return [{ test_id: 'a' }, { test_id: 'b' }]
      },
      refs,
      { deps: null, read: null },
      silentLogger
    )

    await loader.load('initialization')
    selection.focus({ test_id: 'b' })
    await nextTick()
    expect(JSON.parse(localStorage.getItem('module[test]'))).toEqual(['b'])

    shouldFail = true
    await loader.load('dependencies')
    await nextTick()

    expect(selection.focusedId.value).toBe('b')
    expect(JSON.parse(localStorage.getItem('module[test]'))).toEqual(['b'])
  })

  // Syncs settle in completion order, not start order, so the store must ignore
  // any result that is no longer the newest - otherwise a slow failure lands on
  // top of a newer success and the pane shows an error over data it already has.
  it('does not let a slow failure clobber a newer success', async () => {
    const gates = []
    const store = makeLoader(
      () =>
        new Promise((resolve, reject) => {
          gates.push({ resolve, reject })
        })
    )

    const slow = store.load('retry') // generation 1
    const fast = store.load('socket event') // generation 2

    gates[1].resolve([{ test_id: 'fresh' }])
    await fast
    expect(store.records.value).toHaveLength(1)
    expect(store.error.value).toBeNull()

    gates[0].reject(new Error('slow boom'))

    // The discarded call says so, rather than reporting a failure the store
    // never adopted.
    await expect(slow).resolves.toEqual({ ok: false, error: null, superseded: true })
    expect(store.error.value).toBeNull()
    expect(store.records.value).toEqual([expect.objectContaining({ test_id: 'fresh' })])
    expect(store.pending.value).toBe(false)
  })

  it('does not let a slow success clobber a newer result', async () => {
    const gates = []
    const store = makeLoader(
      () =>
        new Promise((resolve) => {
          gates.push(resolve)
        })
    )

    const first = store.load('initialization')
    const second = store.load('dependencies')

    // Resolve the newer one first, then the older.
    gates[1]([{ test_id: 'newer' }])
    await second
    gates[0]([{ test_id: 'older' }, { test_id: 'older2' }])
    await first

    expect(store.records.value).toEqual([expect.objectContaining({ test_id: 'newer' })])
    expect(store.pending.value).toBe(false)
  })

  it('clears a previous error once a later sync succeeds', async () => {
    let shouldFail = true
    const store = makeLoader(async () => {
      if (shouldFail) throw new Error('boom')
      return [{ test_id: 'a' }]
    })

    await store.load('initialization')
    expect(store.error.value).toBeInstanceOf(Error)

    shouldFail = false
    await store.load('retry')

    expect(store.error.value).toBeNull()
    expect(store.records.value).toHaveLength(1)
  })

  it('leaves the focused record focused when a sync fails', async () => {
    const records = shallowRef([{ test_id: 'a' }, { test_id: 'b' }])
    const selection = useSelection('test', 'test_id', () => records.value, {})
    selection.focus({ test_id: 'b' })

    const loader = useLoader(
      'test',
      'test_id',
      async () => {
        throw new Error('boom')
      },
      { records, pending: ref(false), error: ref(null), selection, detailed: null },
      { deps: null, read: null },
      silentLogger
    )

    await loader.load('dependencies')

    expect(selection.focusedId.value).toBe('b')
    expect(records.value).toHaveLength(2)
  })

  it('leaves unmet dependencies as an empty list, not an error', async () => {
    const method = vi.fn(async () => [{ test_id: 'a' }])
    const store = makeLoader(method, { deps: () => ({ sample_item_id: null }) })

    await store.load('initialization')

    expect(method).not.toHaveBeenCalled()
    expect(store.records.value).toEqual([])
    expect(store.error.value).toBeNull()
    expect(store.pending.value).toBe(false)
  })

  // refocus() restores the selection and so reaches localStorage. A browser that
  // refuses storage would otherwise turn every successful load into a permanent
  // "could not load this list" that the retry button can never clear, because
  // the throw is deterministic.
  it('does not report a state-restoration fault as a failed load', async () => {
    const selection = {
      prepRefocus: () => () => {
        throw new Error('localStorage is disabled')
      }
    }
    const store = makeLoader(async () => [{ test_id: 'a' }], { selection })

    const outcome = await store.load('initialization')

    expect(outcome.ok).toBe(true)
    expect(store.error.value).toBeNull()
    expect(store.records.value).toHaveLength(1)
    expect(store.pending.value).toBe(false)
    expect(silentLogger.error).toHaveBeenCalled()
  })
})

// Reload events can arrive faster than one read takes (a batch pass sends
// several, and every one starts a sync). When only the newest sync could write,
// every read was superseded before it ended: the store stayed on the rows from
// before the burst, and `pending` on, for as long as the burst lasted.
describe('useLoader sync through a burst of reloads', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  /** A loader whose reads each end when the test says, in any order. */
  const gated = (options) => {
    const gates = []
    const store = makeLoader(
      (args) =>
        new Promise((resolve, reject) => {
          gates.push({ args, resolve, reject })
        }),
      options
    )
    return { store, gates }
  }
  const ids = (store) => store.records.value.map((r) => r.test_id)

  it('writes each read of the same dependencies as it lands, in the order they started', async () => {
    vi.useFakeTimers()
    try {
      let n = 0
      const store = makeLoader(() => {
        const mine = ++n
        return new Promise((resolve) =>
          setTimeout(() => resolve([{ test_id: `read ${mine}` }]), 1000)
        )
      })

      const first = store.load('socket event')
      await vi.advanceTimersByTimeAsync(300)
      const second = store.load('socket event')
      await vi.advanceTimersByTimeAsync(300)
      const third = store.load('socket event')

      // t = 1.0 s: the first read is written though two newer ones run.
      await vi.advanceTimersByTimeAsync(400)
      await expect(first).resolves.toEqual({ ok: false, error: null, superseded: true })
      expect(ids(store)).toEqual(['read 1'])
      expect(store.pending.value).toBe(true)

      // t = 1.3 s: the second replaces it.
      await vi.advanceTimersByTimeAsync(300)
      await second
      expect(ids(store)).toEqual(['read 2'])
      expect(store.pending.value).toBe(true)

      // t = 1.6 s: the third, the newest, replaces it and ends `pending`.
      await vi.advanceTimersByTimeAsync(300)
      await expect(third).resolves.toEqual({ ok: true, error: null, superseded: false })
      expect(ids(store)).toEqual(['read 3'])
      expect(store.pending.value).toBe(false)
      expect(store.error.value).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('discards an older read that lands after a newer one has written', async () => {
    const { store, gates } = gated()
    const loads = [
      store.load('socket event'),
      store.load('socket event'),
      store.load('socket event')
    ]

    gates[1].resolve([{ test_id: 'second' }])
    await loads[1]
    expect(ids(store)).toEqual(['second'])

    gates[0].resolve([{ test_id: 'first' }])
    await loads[0]
    expect(ids(store)).toEqual(['second'])
    expect(store.pending.value).toBe(true)

    gates[2].resolve([{ test_id: 'third' }])
    await loads[2]
    expect(ids(store)).toEqual(['third'])
    expect(store.pending.value).toBe(false)
  })

  it('discards a superseded failure, leaving the newer read to finish', async () => {
    const { store, gates } = gated()
    const older = store.load('socket event')
    const newer = store.load('socket event')

    gates[0].reject(new Error('older boom'))
    await expect(older).resolves.toEqual({ ok: false, error: null, superseded: true })
    expect(store.error.value).toBeNull()
    expect(store.pending.value).toBe(true)

    gates[1].resolve([{ test_id: 'newer' }])
    await newer
    expect(ids(store)).toEqual(['newer'])
    expect(store.error.value).toBeNull()
    expect(store.pending.value).toBe(false)
  })

  // The newest sync's outcome is the last word: its failure is what the pane
  // shows, and an older read landing after it would change the rows under it.
  it('discards an older read that lands after the newest one failed', async () => {
    const { store, gates } = gated()
    const older = store.load('socket event')
    const newer = store.load('socket event')

    const failure = new Error('newer boom')
    gates[1].reject(failure)
    await newer
    expect(store.error.value).toBe(failure)

    gates[0].resolve([{ test_id: 'older' }])
    await older
    expect(store.records.value).toEqual([])
    expect(store.error.value).toBe(failure)
  })

  it('never writes a read of other dependencies under the newest ones', async () => {
    const sample = ref('A')
    const { store, gates } = gated({ deps: () => ({ sample_item_id: sample.value }) })

    const ofA = store.load('initialization')
    sample.value = 'B'
    const ofB = store.load('dependencies')

    gates[0].resolve([{ test_id: 'row of A' }])
    await ofA
    expect(store.records.value).toEqual([])
    expect(store.pending.value).toBe(true)

    gates[1].resolve([{ test_id: 'row of B' }])
    await ofB
    expect(ids(store)).toEqual(['row of B'])
    expect(gates[1].args).toEqual({ sample_item_id: 'B' })
  })

  // A sync whose dependencies could not be resolved reads nothing, and so
  // nothing older may be written in its name.
  it('writes no older read under a sync whose dependencies threw', async () => {
    let broken = false
    const { store, gates } = gated({
      deps: () => {
        if (broken) throw new Error('no deps')
        return { sample_item_id: 'A' }
      }
    })

    const older = store.load('socket event')
    broken = true
    const newer = store.load('socket event')
    await newer
    expect(store.error.value).toBeInstanceOf(Error)

    gates[0].resolve([{ test_id: 'older' }])
    await older
    expect(store.records.value).toEqual([])
  })
})

// `reloading` tells a pane it may keep the rows drawn through a sync: they are
// the rows of what is being read again. Never another sample's rows, and never
// rows the pane is not showing.
describe('useLoader reloading', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  const gatedOn = (sample) => {
    const gates = []
    const store = makeLoader(
      () =>
        new Promise((resolve, reject) => {
          gates.push({ resolve, reject })
        }),
      { deps: () => ({ sample_item_id: sample.value }) }
    )
    return { store, gates }
  }

  it('is false on a first load, with no rows to keep', async () => {
    const { store, gates } = gatedOn(ref('A'))
    const load = store.load('initialization')
    expect(store.pending.value).toBe(true)
    expect(store.reloading.value).toBe(false)
    gates[0].resolve([{ test_id: 'a' }])
    await load
    expect(store.reloading.value).toBe(false)
  })

  it('is true while the dependencies of the rows shown are read again, through a burst', async () => {
    const { store, gates } = gatedOn(ref('A'))
    const first = store.load('initialization')
    gates[0].resolve([{ test_id: 'a' }])
    await first

    const loads = [store.load('socket event'), store.load('socket event')]
    expect(store.reloading.value).toBe(true)
    gates[1].resolve([{ test_id: 'a' }])
    await loads[0]
    expect(store.reloading.value).toBe(true)
    gates[2].resolve([{ test_id: 'a' }])
    await loads[1]
    expect(store.pending.value).toBe(false)
    expect(store.reloading.value).toBe(false)
  })

  it("is false on a change of dependencies, whose rows shown are another sample's", async () => {
    const sample = ref('A')
    const { store, gates } = gatedOn(sample)
    const first = store.load('initialization')
    gates[0].resolve([{ test_id: 'a' }])
    await first

    sample.value = 'B'
    const second = store.load('dependencies')
    expect(store.pending.value).toBe(true)
    expect(store.reloading.value).toBe(false)

    // And back: once B's rows land, a read of B again is a reload.
    gates[1].resolve([{ test_id: 'b' }])
    await second
    store.load('socket event')
    expect(store.reloading.value).toBe(true)
  })

  // The error is drawn in place of the rows, so a retry shows the spinner.
  it('is false on a retry after a failure, whose rows are not shown', async () => {
    const { store, gates } = gatedOn(ref('A'))
    const first = store.load('initialization')
    gates[0].resolve([{ test_id: 'a' }])
    await first
    const failed = store.load('socket event')
    gates[1].reject(new Error('boom'))
    await failed

    store.load('retry')
    expect(store.pending.value).toBe(true)
    expect(store.reloading.value).toBe(false)
  })
})

// The card reads the focused row, and the selection follows the rows by id: a
// burst that wrote nothing until it ended left the card on the row from before
// it, and a second undo from that card was refused as stale.
describe('useLoader focus through a burst of reloads', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('moves the focused row onto the first rows that land', async () => {
    const records = shallowRef([])
    const selection = useSelection('test', 'test_id', () => records.value, {})
    const gates = []
    const loader = useLoader(
      'test',
      'test_id',
      () => new Promise((resolve) => gates.push(resolve)),
      { records, pending: ref(false), error: ref(null), selection, detailed: null },
      { deps: null, read: null },
      silentLogger
    )

    const first = loader.load('initialization')
    gates[0]([
      { test_id: 'a', tier: 'before' },
      { test_id: 'b', tier: 'before' }
    ])
    await first
    selection.focus(records.value[1])
    expect(selection.focused.value.tier).toBe('before')

    const burst = [
      loader.load('socket event'),
      loader.load('socket event'),
      loader.load('socket event')
    ]
    gates[1]([
      { test_id: 'a', tier: 'undone' },
      { test_id: 'b', tier: 'undone' }
    ])
    await burst[0]

    expect(selection.focusedId.value).toBe('b')
    expect(selection.focused.value.tier).toBe('undone')
  })
})
