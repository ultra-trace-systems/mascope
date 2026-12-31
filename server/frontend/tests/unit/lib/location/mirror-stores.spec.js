import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { effectScope, reactive, ref, watch } from 'vue'

// The address-bar mirror and Back on the real data stores: the chain is made
// of useData/useSelection stores, each loading from a fake API that answers
// after a delay set per store, so a list can still be loading when the
// reader moves on. The browser's history is the test environment's own: Back
// steps through the entries the mirror wrote and fires popstate.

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
vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('@/lib/clipboard', () => ({ copyText: vi.fn(async () => true) }))
// With the peak-assignment feature: the batch peak card rides in the address.
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))

import { useData } from '@/lib/store/data'
import { locationFromQuery, useLocation } from '@/lib/location'
import { useBatchPeakCard } from '@/lib/panes/PaneBrowserMatch/stores/batchPeakCard.js'
import {
  HISTORY_KEY,
  useBatchLedgerReturn
} from '@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js'

const DEBOUNCE_MS = 300

// One workspace and dataset with three batches. A and B have samples; each
// sample has three peaks, and each batch three batch peaks.
const ROWS = {
  workspace: () => [{ workspace_id: 'w1' }],
  dataset: () => [{ dataset_id: 'd1' }],
  batch: () => ['A', 'B', 'C'].map((id) => ({ sample_batch_id: id })),
  sample: ({ sample_batch_id }) =>
    ({ A: ['a1', 'a2'], B: ['b1'], C: ['c1'] })[sample_batch_id].map((id) => ({
      sample_item_id: id
    })),
  peak: ({ sample_item_id }) => [1, 2, 3].map((n) => ({ peak_id: `p${n}-${sample_item_id}` })),
  batchPeak: ({ sample_batch_id }) =>
    sample_batch_id ? [1, 2, 3].map((n) => ({ batch_peak_id: `bp${n}-${sample_batch_id}` })) : [],
  collection: () => [{ target_collection_id: 'tc1' }],
  ion: () => [{ target_ion_id: 'i1' }]
}

// How long each store's load takes, per test, and which stores' loads fail.
let latency
let failing

const loader = (name) => (params) =>
  new Promise((resolve, reject) =>
    setTimeout(
      () => (failing.has(name) ? reject(new Error('offline')) : resolve(ROWS[name](params))),
      latency[name]
    )
  )

let scope

const makeChain = () => {
  const s = {}
  const store = (name, filter, options) => {
    s[name] = reactive(useData(filter, loader(name), options))
    return s[name]
  }
  store('workspace', 'workspace', {
    key: 'workspace_id',
    selection: { mode: 'binary', persist: true }
  })
  store('dataset', 'dataset', {
    key: 'dataset_id',
    deps: () => ({ workspace_id: s.workspace.focusedId }),
    selection: { mode: 'binary', persist: true }
  })
  store('batch', 'batch', {
    key: 'sample_batch_id',
    deps: () => ({ dataset_id: s.dataset.focusedId }),
    selection: { persist: true }
  })
  store('sample', 'sample', {
    key: 'sample_item_id',
    deps: () => ({ sample_batch_id: s.batch.focusedId }),
    selection: { mode: 'multiple', persist: true }
  })
  store('peak', 'peak', {
    key: 'peak_id',
    deps: () => ({ sample_item_id: s.sample.focusedId }),
    selection: { persist: true }
  })
  // The Batch peaks ledger, as stores/data/modules/batchPeak/ledger.js has
  // it: the batch its rows were read for beside them.
  const batchOfRows = new WeakMap()
  const rowsBatch = ref(null)
  const ledger = useData(
    'batch_peak',
    async (params) => {
      const rows = await loader('batchPeak')(params)
      batchOfRows.set(rows, params.sample_batch_id)
      return rows
    },
    {
      key: 'batch_peak_id',
      deps: () => ({ sample_batch_id: s.batch.focusedId }),
      selection: { mode: 'multiple' }
    }
  )
  watch(
    ledger.list,
    (list) => {
      if (batchOfRows.has(list)) rowsBatch.value = batchOfRows.get(list)
    },
    { flush: 'sync' }
  )
  s.batchPeak = reactive({ ...ledger, rowsBatch })
  store('collection', 'match_collection', {
    key: 'target_collection_id',
    deps: () =>
      s.sample.focusedId
        ? { sample_item_id: s.sample.focusedId }
        : { sample_batch_id: s.batch.focusedId },
    selection: { persist: true }
  })
  store('ion', 'match_ion', {
    key: 'target_ion_id',
    deps: () => ({
      target_collection_id: s.collection.focusedId,
      ...(s.sample.focusedId
        ? { sample_item_ids: [s.sample.focusedId] }
        : { sample_batch_id: s.batch.focusedId })
    }),
    selection: { mode: 'multiple', persist: true }
  })
  return s
}

let chain
let location

// Let every load and write due within `ms` happen.
const wait = (ms) => vi.advanceTimersByTimeAsync(ms)
const settle = () => wait(5000)

const query = () => new URLSearchParams(window.location.search)

const openSample = (id) => chain.sample.focus({ sample_item_id: id })
const openBatch = (id) => chain.batch.focus({ sample_batch_id: id })
const focusPeak = (id) => chain.peak.focus({ peak_id: id })

beforeEach(async () => {
  setActivePinia(createPinia())
  localStorage.clear()
  vi.useFakeTimers()
  failing = new Set()
  latency = {
    workspace: 50,
    dataset: 50,
    batch: 50,
    sample: 50,
    peak: 50,
    batchPeak: 50,
    collection: 50,
    ion: 50
  }
  window.history.replaceState({ position: 1, current: '/' }, '', '/')
  scope = effectScope()
  scope.run(() => {
    chain = makeChain()
  })
  app.current = reactive({
    data: {
      workspace: chain.workspace,
      dataset: chain.dataset,
      batch: chain.batch,
      sample: chain.sample,
      peak: chain.peak,
      batchPeak: chain.batchPeak,
      match: {
        collection: chain.collection,
        ion: chain.ion,
        visualized: { ion: null, isotopeSelected: null, set: vi.fn() }
      }
    },
    ui: {
      // A restored tab is the scope of the ledger (lib/ledger/scope.js), as
      // the tab store's hydrate sets it.
      tab: {
        active: 'batch',
        hydrate: vi.fn((tab) => {
          if (tab) app.current.ui.tab.active = tab
        }),
        endHydrate: vi.fn()
      },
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
  location = useLocation()
  auth.login()
  chain.workspace.load('initialization')
  await settle()
  chain.workspace.focus({ workspace_id: 'w1' })
  await settle()
  chain.dataset.focus({ dataset_id: 'd1' })
  await settle()
})

afterEach(() => {
  // The card's store, made by the location's first read, and the ledger's
  // way back it makes: each listens on the window.
  useBatchPeakCard().$dispose()
  useBatchLedgerReturn().$dispose()
  location?.$dispose()
  scope.stop()
  vi.restoreAllMocks()
  vi.useRealTimers()
  window.history.replaceState(null, '', '/')
})

describe('Back on the real stores', () => {
  it('lands on the view before, when pressed while the new one still loads', async () => {
    openBatch('A')
    await settle()
    openBatch('B')
    await settle()

    // b1 opened in B, and Back pressed while its peaks still load.
    latency.peak = 3000
    openSample('b1')
    await wait(DEBOUNCE_MS + 100)
    expect(chain.peak.pending).toBe(true)
    window.history.back()
    await settle()

    expect(chain.batch.focusedId).toBe('B')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().get('b')).toBe('B')
    expect(query().has('s')).toBe(false)
  })

  it('gives a batch left before it loaded an entry of its own', async () => {
    openBatch('A')
    await settle()
    latency.sample = 3000
    openBatch('B')
    await wait(DEBOUNCE_MS + 100)
    openBatch('C')
    await settle()

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('B')
    expect(query().get('b')).toBe('B')
    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
  })

  it('ends two quick Backs on the place of the second', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    openBatch('B')
    await settle()

    // Twice, before A's samples have loaded.
    latency.sample = 2000
    window.history.back()
    await wait(100)
    window.history.back()
    await settle()

    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().get('b')).toBe('A')
    expect(query().has('s')).toBe(false)
    // Forward is still the sample.
    window.history.forward()
    await settle()
    expect(chain.sample.selectedIds).toEqual(['a1'])
  })

  it('keeps the entry gone back to when the reader moves on at once', async () => {
    openBatch('A')
    await settle()
    openBatch('B')
    await settle()

    window.history.back()
    await wait(50)
    openBatch('C')
    await settle()
    expect(query().get('b')).toBe('C')

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(query().get('b')).toBe('A')
  })

  it('keeps the entry gone back to when the reader moves on while lists load', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    openBatch('B')
    await settle()

    // Back onto a1: its peaks are slow, and C is opened while they load.
    latency.peak = 3000
    window.history.back()
    await wait(500)
    expect(chain.sample.selectedIds).toEqual(['a1'])
    expect(chain.peak.pending).toBe(true)
    openBatch('C')
    await settle()

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual(['a1'])
  })

  it('keeps the entry gone back to when a sample is opened while its ions load', async () => {
    openBatch('A')
    await settle()
    chain.collection.focus({ target_collection_id: 'tc1' })
    await settle()
    openBatch('B')
    await settle()

    latency.ion = 3000
    window.history.back()
    await wait(500)
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.ion.pending).toBe(true)
    openSample('a2')
    await settle()
    expect(query().get('s')).toBe('a2')

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().get('c')).toBe('tc1')
  })

  it('steps Back through the peaks browsed in a sample, then to the batch', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    // The first peak fills the sample's entry; each other one is a step.
    for (const id of ['p1-a1', 'p2-a1', 'p3-a1']) {
      focusPeak(id)
      await settle()
    }
    expect(query().get('p')).toBe('p3-a1')

    window.history.back()
    await settle()
    expect(chain.peak.focusedId).toBe('p2-a1')
    expect(query().get('p')).toBe('p2-a1')
    window.history.back()
    await settle()
    expect(chain.peak.focusedId).toBe('p1-a1')
    expect(chain.sample.selectedIds).toEqual(['a1'])
    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual([])
    expect(query().has('p')).toBe(false)

    window.history.forward()
    await settle()
    expect(chain.peak.focusedId).toBe('p1-a1')
    window.history.forward()
    await settle()
    expect(chain.peak.focusedId).toBe('p2-a1')
  })

  it('keeps a sample switch one step when the followed peak lands late', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    focusPeak('p1-a1')
    await settle()
    const entries = window.history.length

    // Another sample in place. The focus follow carries the peak into it once
    // its counterpart read answers, 1.5 s on: long after the new peaks load.
    openSample('a2')
    setTimeout(() => focusPeak('p1-a2'), 1500)
    await settle()
    expect(chain.peak.focusedId).toBe('p1-a2')
    expect(query().get('s')).toBe('a2')
    expect(query().get('p')).toBe('p1-a2')
    expect(window.history.length).toBe(entries)

    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.sample.selectedIds).toEqual([])
  })

  it('keeps a sample switch one step when the followed peak lands with the new peaks', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    focusPeak('p1-a1')
    await settle()
    const entries = window.history.length

    // The counterpart read answered first: the follow focuses the peak as soon
    // as the new sample's peaks have loaded, before the mirror writes.
    const stop = watch(
      () => chain.peak.pending,
      (pending) => {
        if (!pending && chain.sample.focusedId === 'a2') focusPeak('p1-a2')
      }
    )
    openSample('a2')
    await settle()
    stop()
    expect(query().get('s')).toBe('a2')
    expect(query().get('p')).toBe('p1-a2')
    expect(window.history.length).toBe(entries)
  })
})

describe("the batch peak's card on the real stores", () => {
  const card = () => useBatchPeakCard()
  // A reload, or a copied link opened: the address is applied at sign-in.
  const openLink = async (search) => {
    window.history.replaceState({ position: 1, current: `/?${search}` }, '', `/?${search}`)
    location.importFromUrl()
  }

  it('steps Back and Forward through the cards opened from the ledger', async () => {
    openBatch('A')
    await settle()
    // The first card fills the batch's entry; each other one is a step.
    for (const id of ['bp1-A', 'bp2-A', 'bp3-A']) {
      card().open(id)
      await settle()
    }
    expect(query().get('bp')).toBe('bp3-A')

    window.history.back()
    // The hold ends as the card is restored, not at its next poll.
    await wait(50)
    expect(location.hydrating).toBe(false)
    await settle()
    expect(card().openId).toBe('bp2-A')
    expect(query().get('bp')).toBe('bp2-A')
    // A Back takes the keyboard focus nowhere: the card does not claim it.
    expect(card().focusHeading).toBe(false)
    window.history.back()
    await settle()
    expect(card().openId).toBe('bp1-A')
    expect(query().get('bp')).toBe('bp1-A')
    window.history.back()
    await settle()
    expect(card().openId).toBe(null)
    expect(query().has('bp')).toBe(false)

    window.history.forward()
    await settle()
    expect(card().openId).toBe('bp1-A')
    expect(chain.batch.focusedId).toBe('A')
    window.history.forward()
    await settle()
    expect(card().openId).toBe('bp2-A')
    expect(query().get('bp')).toBe('bp2-A')
  })

  it('closes the card on Back to the entry before the first, and steps into it again', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    const entries = window.history.length
    card().open('bp1-A')
    await settle()
    // The first card rewrites the sample's entry; closing it does too.
    expect(window.history.length).toBe(entries)
    card().close()
    await settle()
    expect(window.history.length).toBe(entries)
    expect(query().has('bp')).toBe(false)
  })

  it('closes the card on Back onto an entry of the same batch without one', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    chain.sample.unfocus()
    await settle()
    card().open('bp1-A')
    await settle()
    expect(query().get('bp')).toBe('bp1-A')

    // Back onto a1's entry, opened before the card was.
    window.history.back()
    await settle()
    expect(chain.sample.selectedIds).toEqual(['a1'])
    expect(card().openId).toBe(null)
    expect(query().has('bp')).toBe(false)
  })

  it('drops a restored card the ledger does not list', async () => {
    await openLink('w=w1&d=d1&b=A&bp=bp9-A&tab=batch&v=1')
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(card().openId).toBe(null)
    expect(query().get('b')).toBe('A')
    expect(query().has('bp')).toBe(false)
  })

  it('opens a restored card once the ledger lands', async () => {
    latency.batchPeak = 3000
    await openLink('w=w1&d=d1&b=A&bp=bp2-A&tab=batch&v=1')
    await wait(2000)
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.batchPeak.pending).toBe(true)
    expect(card().openId).toBe(null)
    // The address keeps the card while its ledger loads.
    expect(query().get('bp')).toBe('bp2-A')

    await settle()
    expect(card().openId).toBe('bp2-A')
    expect(query().get('bp')).toBe('bp2-A')
    // Opened on the address's own scope, without taking the keyboard focus to
    // the card.
    expect(app.current.ui.tab.active).toBe('batch')
    expect(card().focusHeading).toBe(false)
  })

  it('opens a restored card in another batch only once that batch is open', async () => {
    openBatch('B')
    await settle()
    card().open('bp1-B')
    await settle()
    // A card of batch A restored while B's rows are still the ledger's.
    latency.batchPeak = 2000
    await openLink('w=w1&d=d1&b=A&bp=bp3-A&tab=batch&v=1')
    await wait(500)
    expect(chain.batch.focusedId).toBe('A')
    expect(card().openId).toBe(null)
    await settle()
    expect(card().openId).toBe('bp3-A')
  })

  it('opens no card a failed ledger load left from another batch', async () => {
    openBatch('B')
    await settle()
    failing.add('batchPeak')
    // The link names a batch peak of B over batch A, whose ledger fails to
    // load: B's rows stay in the ledger.
    await openLink('w=w1&d=d1&b=A&bp=bp1-B&tab=batch&v=1')
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.batchPeak.list.some((bp) => bp.batch_peak_id === 'bp1-B')).toBe(true)
    expect(card().openId).toBe(null)
  })

  it('drops a restored card at once when its ledger fails to load', async () => {
    failing.add('batchPeak')
    await openLink('w=w1&d=d1&b=A&bp=bp1-A&tab=batch&v=1')
    // The hold ends with the chain, not at its deadline.
    await wait(500)
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.batchPeak.error).toBeTruthy()
    expect(location.hydrating).toBe(false)
    expect(card().openId).toBe(null)
    await settle()
    expect(query().get('b')).toBe('A')
    expect(query().has('bp')).toBe(false)
  })

  // This sample shows the sample's card in the detail column: the batch
  // peak's stays open behind it, hidden (MAS-713).
  it('leaves a card hidden on This sample out of the address, and keeps it open', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    card().open('bp1-A')
    await settle()
    expect(query().get('bp')).toBe('bp1-A')

    app.current.ui.tab.active = 'sample'
    await settle()
    expect(card().openId).toBe('bp1-A')
    expect(query().get('tab')).toBe('sample')
    expect(query().has('bp')).toBe(false)

    // An address of This sample names no card: the hidden one stays open.
    await openLink('w=w1&d=d1&b=A&s=a1&tab=sample&v=1')
    await settle()
    expect(card().openId).toBe('bp1-A')
    expect(query().has('bp')).toBe(false)

    // Whole batch shows it again, and the entry names it.
    app.current.ui.tab.active = 'batch'
    await settle()
    expect(query().get('bp')).toBe('bp1-A')
  })

  it('closes the card for an address of Whole batch that names none', async () => {
    openBatch('A')
    await settle()
    card().open('bp1-A')
    await settle()
    await openLink('w=w1&d=d1&b=A&tab=batch&v=1')
    await settle()
    expect(card().openId).toBe(null)
    expect(query().has('bp')).toBe(false)
  })

  it('closes a card hidden on This sample for an address that names another', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    card().open('bp1-A')
    await settle()
    app.current.ui.tab.active = 'sample'
    await settle()
    // A link to another card of the batch while its ledger reloads: the
    // hidden card is not the one named, and does not wait behind the scope.
    latency.batchPeak = 3000
    chain.batchPeak.load('reload')
    await openLink('w=w1&d=d1&b=A&bp=bp2-A&tab=batch&v=1')
    await wait(500)
    expect(chain.batchPeak.pending).toBe(true)
    expect(card().openId).toBe(null)
    await settle()
    expect(card().openId).toBe('bp2-A')
    expect(app.current.ui.tab.active).toBe('batch')
    expect(query().get('bp')).toBe('bp2-A')
  })

  it('keeps This sample on a reload of an address written there', async () => {
    openBatch('A')
    await settle()
    openSample('a1')
    await settle()
    card().open('bp1-A')
    await settle()
    app.current.ui.tab.active = 'sample'
    await settle()
    await openLink(query().toString())
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(app.current.ui.tab.active).toBe('sample')
    expect(query().has('bp')).toBe(false)
  })

  it('restores the card on Back across a reload of the batches', async () => {
    openBatch('A')
    await settle()
    card().open('bp1-A')
    await settle()
    // Another dataset, as far as the chain goes: the batch closes, and the
    // ledger empties.
    chain.dataset.unfocus()
    await settle()
    expect(query().has('b')).toBe(false)

    latency.batch = 1000
    window.history.back()
    await settle()
    expect(chain.batch.focusedId).toBe('A')
    expect(card().openId).toBe('bp1-A')
    expect(query().get('bp')).toBe('bp1-A')
  })

  it('ends a card restore when a newer apply names no card', async () => {
    latency.batchPeak = 3000
    await openLink('w=w1&d=d1&b=A&bp=bp1-A&tab=batch&v=1')
    await wait(500)
    location.apply(locationFromQuery('w=w1&d=d1&b=A&tab=batch&v=1'))
    await settle()
    expect(card().openId).toBe(null)
    expect(query().has('bp')).toBe(false)
  })

  it('opens no restored card once the reader has left its batch', async () => {
    latency.batchPeak = 3000
    await openLink('w=w1&d=d1&b=A&bp=bp2-A&tab=batch&v=1')
    await wait(1000)
    expect(chain.batch.focusedId).toBe('A')
    expect(chain.batchPeak.pending).toBe(true)
    // B, then A again, while the ledger the card waited for still loads.
    openBatch('B')
    await wait(100)
    openBatch('A')
    await settle()
    expect(card().openId).toBe(null)
    expect(query().has('bp')).toBe(false)
  })

  // happy-dom fires popstate within history.back(); a browser fires it a
  // task later.
  it.each([
    ['within the Back', false],
    ['a task after the Back', true]
  ])(
    "keeps the card a sample's card asked for over the ledger's entry (popstate %s)",
    async (_, later) => {
      if (later) {
        const back = window.history.back.bind(window.history)
        vi.spyOn(window.history, 'back').mockImplementation(() => setTimeout(back, 0))
      }
      openBatch('A')
      await settle()
      const ledgerReturn = useBatchLedgerReturn()
      card().open('bp3-A')
      await settle()
      card().open('bp1-A')
      await settle()
      // The reader leaves the ledger from bp1's row into a1, as the ledger does.
      ledgerReturn.leaveFromRow('bp1-A', 'a1')
      openSample('a1')
      // The ledger opens the row's sample on This sample.
      app.current.ui.tab.active = 'sample'
      await settle()
      expect(query().get('s')).toBe('a1')
      const position = window.history.state.position
      const pushState = vi.spyOn(window.history, 'pushState')

      // *Open the batch peak* on a1's card, for another batch peak: the card
      // opens, and the way up is the browser's Back onto the ledger's entry,
      // whose address names bp1.
      card().openFromSample('bp2-A')
      await settle()
      expect(chain.sample.selectedIds).toEqual([])
      expect(card().openId).toBe('bp2-A')
      expect(query().get('bp')).toBe('bp2-A')
      expect(query().has('s')).toBe(false)
      // The ledger's own entry, rewritten: no step was added. (happy-dom drops
      // the entries ahead on a rewrite, as a browser does not, so Forward onto
      // the sample is not read here.)
      expect(window.history.state.position).toBe(position - 1)
      expect(window.history.state[HISTORY_KEY]).toMatchObject({ level: 'batch', batchId: 'A' })
      expect(pushState).not.toHaveBeenCalled()

      // The card asked for wins over that entry alone: Back onto the one before
      // is its own card.
      window.history.back()
      await settle()
      expect(card().openId).toBe('bp3-A')
      expect(query().get('bp')).toBe('bp3-A')
    }
  )

  it("takes nothing over a later entry when the sample's way up added one", async () => {
    openBatch('A')
    await settle()
    card().open('bp1-A')
    await settle()
    // a1 opened from the sample table, not from a ledger row: the way up adds
    // the ledger's entry of its own, with no Back to wait for.
    openSample('a1')
    app.current.ui.tab.active = 'sample'
    await settle()
    card().openFromSample('bp2-A')
    await settle()
    // Whole batch, the sample still focused for the spectrum (MAS-713).
    expect(app.current.ui.tab.active).toBe('batch')
    expect(chain.sample.selectedIds).toEqual(['a1'])
    expect(card().openId).toBe('bp2-A')
    expect(query().get('bp')).toBe('bp2-A')
    // Nothing is left for a later popstate to take.
    expect(card().takeCarried()).toBe(null)

    // Back onto a1's entry, This sample: it names no card, and the one open
    // stays, hidden.
    window.history.back()
    await settle()
    expect(app.current.ui.tab.active).toBe('sample')
    expect(chain.sample.selectedIds).toEqual(['a1'])
    expect(card().openId).toBe('bp2-A')
    expect(query().has('bp')).toBe(false)
  })

  it("adds its popstate handler before the ledger's way back adds its own", () => {
    useBatchPeakCard().$dispose()
    useBatchLedgerReturn().$dispose()
    location.$dispose()
    const add = vi.spyOn(window, 'addEventListener')
    const remove = vi.spyOn(window, 'removeEventListener')
    location = useLocation()
    const handlers = add.mock.calls.filter(([type]) => type === 'popstate').map(([, fn]) => fn)
    expect(handlers).toHaveLength(2)
    // The second is the ledger's: it goes with that store.
    useBatchLedgerReturn().$dispose()
    expect(remove).toHaveBeenCalledWith('popstate', handlers[1])
    expect(remove).not.toHaveBeenCalledWith('popstate', handlers[0])
  })
})
