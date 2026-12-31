import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { HISTORY_KEY, useBatchLedgerReturn } =
  await import('@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js')

const SAMPLES = [{ sample_item_id: 's-1' }, { sample_item_id: 's-2' }]

// The ledger's scope is the tab store's `active` (lib/ledger/scope.js): a
// sample given here is open on This sample, and none leaves Whole batch.
function makeApp({ sample = null, batchPeaks = [{ batch_peak_id: 'bp-1' }], scope } = {}) {
  const state = reactive({
    data: {
      batch: { focusedId: 'b-1' },
      batchPeak: { list: batchPeaks },
      sample: {
        list: SAMPLES,
        focusedId: sample,
        focus: vi.fn((s) => {
          state.data.sample.focusedId = s.sample_item_id
        }),
        unfocus: vi.fn(() => {
          state.data.sample.focusedId = null
        })
      }
    },
    ui: { tab: { active: scope ?? (sample ? 'sample' : 'batch') } }
  })
  return state
}

/**
 * A sample opened on This sample, as a jump from a row does: focused, with
 * the ledger on its scope (focusSamplePeak).
 */
const open = (id) => {
  app.data.sample.focusedId = id
  app.ui.tab.active = 'sample'
}

// vue-router's own fields, as it keeps them in every entry it writes.
const ROUTER_STATE = { back: null, current: '/', forward: '/', position: 3, replaced: true }

const entry = () => window.history.state?.[HISTORY_KEY] ?? null
/** The browser's Back or Forward landing on an entry with this state. */
const popTo = (state) => window.dispatchEvent(new PopStateEvent('popstate', { state }))

let store
let pushState
let back

beforeEach(() => {
  window.history.replaceState({ ...ROUTER_STATE }, '')
  pushState = vi.spyOn(window.history, 'pushState')
  // jsdom's traversal is a queued task; the tests land it themselves (popTo).
  back = vi.spyOn(window.history, 'back').mockImplementation(() => {})
})

afterEach(() => {
  store?.$dispose()
  store = null
  vi.restoreAllMocks()
})

function make(options) {
  app = makeApp(options)
  setActivePinia(createPinia())
  store = useBatchLedgerReturn()
  return store
}

describe('batchLedgerReturn: when the way back is offered', () => {
  it('is offered on a sample of a batch that has batch peaks', () => {
    expect(make({ sample: 's-1' }).available).toBe(true)
  })

  // On Whole batch a sample may be focused for the spectrum: no sample's
  // ledger is open, so there is nothing to go back from.
  it('is not offered on Whole batch, a sample focused or not', () => {
    expect(make({ sample: 's-1', scope: 'batch' }).available).toBe(false)
  })

  it('is not offered before the batch has a ledger', () => {
    expect(make({ sample: 's-1', batchPeaks: [] }).available).toBe(false)
  })

  it('is not offered without a sample or without a batch', () => {
    expect(make().available).toBe(false)
    make({ sample: 's-1' })
    app.data.batch.focusedId = null
    expect(store.available).toBe(false)
  })
})

describe('batchLedgerReturn: from a batch ledger row and back', () => {
  it('marks the entry it leaves and pushes the sample, beside vue-router', () => {
    make()
    store.leaveFromRow('bp-1', 's-1')

    expect(pushState).toHaveBeenCalledTimes(1)
    const [pushed] = pushState.mock.calls[0]
    expect(pushed[HISTORY_KEY]).toEqual({
      level: 'sample',
      batchId: 'b-1',
      sampleId: 's-1',
      batchPeakId: 'bp-1',
      overBatch: true
    })
    // One position on from vue-router's entry, with nothing ahead of it.
    expect(pushed).toMatchObject({ position: 4, back: '/', current: '/', forward: null })
    expect(store.origin).toEqual({
      sample_batch_id: 'b-1',
      batch_peak_id: 'bp-1',
      sample_item_id: 's-1'
    })
  })

  it("leaves the entry it came from as the batch ledger's, naming the row", () => {
    make()
    const replace = vi.spyOn(window.history, 'replaceState')
    store.leaveFromRow('bp-1', 's-1')
    const [left] = replace.mock.calls[0]
    expect(left).toMatchObject({ ...ROUTER_STATE })
    expect(left[HISTORY_KEY]).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: 'bp-1' })
  })

  it("the control is the browser's own Back after a jump", () => {
    make()
    store.leaveFromRow('bp-1', 's-1')
    open('s-1')

    store.back()
    expect(back).toHaveBeenCalledTimes(1)
    // Nothing more until the browser lands on the entry behind.
    expect(app.ui.tab.active).toBe('sample')

    popTo({
      ...ROUTER_STATE,
      [HISTORY_KEY]: { level: 'batch', batchId: 'b-1', batchPeakId: 'bp-1' }
    })
    // Whole batch again; the sample stays focused, for the spectrum.
    expect(app.ui.tab.active).toBe('batch')
    expect(app.data.sample.unfocus).not.toHaveBeenCalled()
    expect(app.data.sample.focusedId).toBe('s-1')
    expect(store.reveal).toBe('bp-1')
  })

  it('Forward opens the sample again, from the same row', () => {
    make()
    store.origin = null
    popTo({
      ...ROUTER_STATE,
      [HISTORY_KEY]: { level: 'sample', batchId: 'b-1', sampleId: 's-2', batchPeakId: 'bp-1' }
    })
    expect(app.data.sample.focus).toHaveBeenCalledWith(SAMPLES[1])
    expect(app.ui.tab.active).toBe('sample')
    expect(store.origin).toEqual({
      sample_batch_id: 'b-1',
      batch_peak_id: 'bp-1',
      sample_item_id: 's-2'
    })
  })

  it('a step through the members keeps the row, on the same entry', () => {
    make()
    store.leaveFromRow('bp-1', 's-1')
    store.stepped('s-2')
    open('s-2')

    expect(entry()).toMatchObject({ level: 'sample', sampleId: 's-2', batchPeakId: 'bp-1' })
    expect(pushState).toHaveBeenCalledTimes(1)
    store.back()
    expect(back).toHaveBeenCalledTimes(1)
  })
})

// The batch peak's card stays beside a sample's ledger, so its ticks open a
// sample with another one open.
describe('batchLedgerReturn: from the batch card, with a sample open', () => {
  const opened = (id) => {
    store.leaveFromRow('bp-1', id)
    open(id)
  }

  it("keeps the first sample's entry under the second's, with its mark", () => {
    make()
    opened('s-1')
    const first = entry()
    const replace = vi.spyOn(window.history, 'replaceState')
    opened('s-2')

    expect(replace.mock.calls.map(([state]) => state[HISTORY_KEY])).toEqual([first])
    expect(first).toMatchObject({ sampleId: 's-1', overBatch: true })
    expect(pushState).toHaveBeenCalledTimes(2)
    // No batch ledger is behind it.
    expect(entry()).toEqual({
      level: 'sample',
      batchId: 'b-1',
      sampleId: 's-2',
      batchPeakId: 'bp-1'
    })
    store.back()
    expect(back).not.toHaveBeenCalled()
    expect(store.reveal).toBe('bp-1')
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: 'bp-1' })
  })

  it('Back opens the first sample again, and its own way back is still Back', () => {
    make()
    opened('s-1')
    const first = window.history.state
    opened('s-2')
    window.history.replaceState(first, '')
    popTo(first)
    expect(app.data.sample.focusedId).toBe('s-1')
    store.back()
    expect(back).toHaveBeenCalledTimes(1)
  })

  it("names a sample the list opened on its entry, not the current one's", () => {
    make()
    opened('s-1')
    open('s-3')
    const replace = vi.spyOn(window.history, 'replaceState')
    opened('s-2')
    expect(replace.mock.calls[0][0][HISTORY_KEY]).toEqual({
      level: 'sample',
      batchId: 'b-1',
      sampleId: 's-3',
      batchPeakId: null
    })
  })

  it('names the row the open sample came from on an entry it writes anew', () => {
    make()
    opened('s-1')
    window.history.replaceState({ ...ROUTER_STATE }, '')
    const replace = vi.spyOn(window.history, 'replaceState')
    store.leaveFromRow('bp-2', 's-2')
    expect(replace.mock.calls[0][0][HISTORY_KEY]).toMatchObject({
      sampleId: 's-1',
      batchPeakId: 'bp-1'
    })
  })

  it("takes no other batch's or level's entry for the sample's", () => {
    for (const other of [
      { level: 'sample', batchId: 'b-2', sampleId: 's-1', overBatch: true },
      { level: 'batch', batchId: 'b-1', sampleId: 's-1', overBatch: true }
    ]) {
      make({ sample: 's-1' })
      window.history.replaceState({ ...ROUTER_STATE, [HISTORY_KEY]: other }, '')
      const replace = vi.spyOn(window.history, 'replaceState')
      store.leaveFromRow('bp-1', 's-2')
      expect(replace.mock.calls[0][0][HISTORY_KEY]).toEqual({
        level: 'sample',
        batchId: 'b-1',
        sampleId: 's-1',
        batchPeakId: null
      })
      replace.mockRestore()
      store.$dispose()
    }
  })

  it('adds no entry for the sample that is open already', () => {
    make()
    opened('s-1')
    const first = entry()
    store.leaveFromRow('bp-1', 's-1')
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(entry()).toEqual(first)
    store.back()
    expect(back).toHaveBeenCalledTimes(1)
  })

  // The batch ledger's entry behind it names the row it was opened from first.
  it("goes back to another batch peak's row, and not to the one it was opened from", () => {
    make()
    opened('s-1')
    store.leaveFromRow('bp-2', 's-1')
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(entry()).toEqual({
      level: 'sample',
      batchId: 'b-1',
      sampleId: 's-1',
      batchPeakId: 'bp-2'
    })

    store.back()
    expect(back).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('batch')
    expect(store.reveal).toBe('bp-2')
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: 'bp-2' })
  })
})

describe('batchLedgerReturn: reached another way', () => {
  it('pushes the batch ledger with no row, so Back returns to the sample', () => {
    make({ sample: 's-2' })
    store.back()

    expect(back).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('batch')
    expect(app.data.sample.unfocus).not.toHaveBeenCalled()
    expect(store.reveal).toBeNull()
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: null })
    const [pushed] = pushState.mock.calls[0]
    expect(pushed).toMatchObject({ position: 4 })

    // The entry behind names the sample, so Back opens its ledger again: it
    // is still focused, so only the scope moves.
    popTo({ ...ROUTER_STATE, [HISTORY_KEY]: { level: 'sample', batchId: 'b-1', sampleId: 's-2' } })
    expect(app.ui.tab.active).toBe('sample')
    expect(app.data.sample.focusedId).toBe('s-2')
  })

  it('brings no row back once the reader moved to a sample the row did not open', () => {
    make()
    store.leaveFromRow('bp-1', 's-1')
    open('s-1')
    // The sample list, not a step: the history entry still names s-1.
    app.data.sample.focusedId = 's-2'

    store.back()
    expect(back).not.toHaveBeenCalled()
    expect(store.reveal).toBeNull()
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: null })
  })

  it('brings the row back when the reader returns to its sample by hand', () => {
    make({ sample: 's-1' })
    store.origin = { sample_batch_id: 'b-1', batch_peak_id: 'bp-1', sample_item_id: 's-1' }
    store.back()
    expect(store.reveal).toBe('bp-1')
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: 'bp-1' })
  })
})

describe('batchLedgerReturn: never Back out of the app', () => {
  /** The browser's Back or Forward: the entry becomes current, then pops. */
  const landOn = (state) => {
    window.history.replaceState(state, '')
    popTo(state)
  }

  it('the sample entry its own fallback wrote is no way back by Back', () => {
    // A sample opened from the sidebar or a shared link.
    make({ sample: 's-1' })
    const replace = vi.spyOn(window.history, 'replaceState')
    store.back()
    // Back onto the entry the fallback left behind the batch entry it pushed.
    const [behind] = replace.mock.calls[0]
    landOn(behind)
    expect(app.data.sample.focusedId).toBe('s-1')

    store.back()
    expect(back).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('batch')
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: null })
  })

  it('a row jump, Back, another sample from the list, the control, Back: still no Back', () => {
    make()
    store.leaveFromRow('bp-1', 's-1')
    open('s-1')
    landOn({
      ...ROUTER_STATE,
      [HISTORY_KEY]: { level: 'batch', batchId: 'b-1', batchPeakId: 'bp-1' }
    })
    expect(app.ui.tab.active).toBe('batch')

    // Another sample, on This sample by a way that writes no entry of its own.
    open('s-2')
    store.back()
    expect(back).not.toHaveBeenCalled()
    landOn({
      ...ROUTER_STATE,
      [HISTORY_KEY]: { level: 'sample', batchId: 'b-1', sampleId: 's-2', batchPeakId: null }
    })
    expect(app.data.sample.focusedId).toBe('s-2')

    store.back()
    expect(back).not.toHaveBeenCalled()
    expect(entry()).toEqual({ level: 'batch', batchId: 'b-1', batchPeakId: null })
  })
})

describe('batchLedgerReturn: entries that name nothing on screen', () => {
  const batchEntry = { level: 'batch', batchId: 'b-1', batchPeakId: 'bp-1' }

  it("ignores another batch's entry", () => {
    make({ sample: 's-1' })
    popTo({ ...ROUTER_STATE, [HISTORY_KEY]: { ...batchEntry, batchId: 'b-2' } })
    expect(app.ui.tab.active).toBe('sample')
  })

  it("ignores an entry that is not this store's", () => {
    make({ sample: 's-1' })
    popTo({ ...ROUTER_STATE })
    popTo(null)
    expect(app.ui.tab.active).toBe('sample')
  })

  it('unfocuses nothing on the batch ledger, and focuses no sample it lacks', () => {
    make()
    popTo({ ...ROUTER_STATE, [HISTORY_KEY]: batchEntry })
    expect(app.data.sample.unfocus).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('batch')
    popTo({ ...ROUTER_STATE, [HISTORY_KEY]: { level: 'sample', batchId: 'b-1', sampleId: 's-9' } })
    expect(app.data.sample.focus).not.toHaveBeenCalled()
    expect(app.ui.tab.active).toBe('batch')
  })

  it('stops listening once disposed', () => {
    make({ sample: 's-1' })
    store.$dispose()
    store = null
    popTo({ ...ROUTER_STATE, [HISTORY_KEY]: batchEntry })
    expect(app.ui.tab.active).toBe('sample')
  })
})

describe('batchLedgerReturn: guards', () => {
  it('writes nothing for a jump without a sample or a batch', () => {
    make()
    store.leaveFromRow('bp-1', null)
    app.data.batch.focusedId = null
    store.leaveFromRow('bp-1', 's-1')
    expect(pushState).not.toHaveBeenCalled()
    expect(store.origin).toBeNull()
  })

  it('a step with no row behind it is no step back to one', () => {
    make()
    window.history.replaceState(
      { ...ROUTER_STATE, [HISTORY_KEY]: { level: 'sample', batchId: 'b-1', sampleId: 's-1' } },
      ''
    )
    store.stepped('s-2')
    expect(store.origin).toBeNull()
    expect(entry().sampleId).toBe('s-1')
  })

  it('goes nowhere without a sample open', () => {
    make()
    store.back()
    expect(pushState).not.toHaveBeenCalled()
    expect(back).not.toHaveBeenCalled()
    expect(app.data.sample.unfocus).not.toHaveBeenCalled()
  })

  it('goes nowhere on Whole batch with a sample focused for the spectrum', () => {
    make({ sample: 's-1', scope: 'batch' })
    store.back()
    expect(pushState).not.toHaveBeenCalled()
    expect(back).not.toHaveBeenCalled()
  })

  it("brings back no row of another batch's", () => {
    make({ sample: 's-1' })
    store.origin = { sample_batch_id: 'b-2', batch_peak_id: 'bp-1', sample_item_id: 's-1' }
    store.back()
    expect(store.reveal).toBeNull()
  })

  it('names the sample on the entry it leaves, so Back can open it again', () => {
    make({ sample: 's-2' })
    const replace = vi.spyOn(window.history, 'replaceState')
    store.back()
    const [left] = replace.mock.calls[0]
    expect(left).toMatchObject({ ...ROUTER_STATE })
    expect(left[HISTORY_KEY]).toEqual({
      level: 'sample',
      batchId: 'b-1',
      sampleId: 's-2',
      batchPeakId: null
    })
  })
})

describe("batchLedgerReturn: the scope switch's This sample", () => {
  it("opens the focused sample's ledger as a step over the batch ledger's", () => {
    make({ sample: 's-2', scope: 'batch' })
    const replace = vi.spyOn(window.history, 'replaceState')
    store.showSample()

    expect(app.ui.tab.active).toBe('sample')
    expect(replace.mock.calls[0][0][HISTORY_KEY]).toEqual({
      level: 'batch',
      batchId: 'b-1',
      batchPeakId: null
    })
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(entry()).toEqual({
      level: 'sample',
      batchId: 'b-1',
      sampleId: 's-2',
      batchPeakId: null,
      overBatch: true
    })
    // Whole batch again is the browser's own Back.
    store.back()
    expect(back).toHaveBeenCalledTimes(1)
  })

  // A sample opened from a row keeps the row on its entry: This sample again
  // writes nothing over it.
  it('leaves the entry of a sample a row opened as it was', () => {
    make()
    store.leaveFromRow('bp-1', 's-1')
    open('s-1')
    const before = entry()
    const replace = vi.spyOn(window.history, 'replaceState')
    store.showSample()

    expect(replace).not.toHaveBeenCalled()
    expect(entry()).toEqual(before)
    expect(store.origin).toMatchObject({ batch_peak_id: 'bp-1', sample_item_id: 's-1' })
  })

  it('does nothing without a focused sample, or on This sample already', () => {
    make({ scope: 'batch' })
    store.showSample()
    expect(app.ui.tab.active).toBe('batch')
    expect(pushState).not.toHaveBeenCalled()
    store.$dispose()

    make({ sample: 's-1' })
    store.showSample()
    expect(pushState).not.toHaveBeenCalled()
  })
})

describe('batchLedgerReturn: a row opened from Whole batch, a sample focused for the spectrum', () => {
  // The entry it leaves is the batch ledger's whatever sample is focused:
  // on Whole batch no sample's ledger is open.
  it("leaves the batch ledger's entry and pushes the sample's, even the same sample", () => {
    make({ sample: 's-1', scope: 'batch' })
    const replace = vi.spyOn(window.history, 'replaceState')
    store.leaveFromRow('bp-1', 's-1')

    expect(replace.mock.calls[0][0][HISTORY_KEY]).toEqual({
      level: 'batch',
      batchId: 'b-1',
      batchPeakId: 'bp-1'
    })
    expect(pushState).toHaveBeenCalledTimes(1)
    expect(entry()).toMatchObject({ level: 'sample', sampleId: 's-1', overBatch: true })
  })
})
