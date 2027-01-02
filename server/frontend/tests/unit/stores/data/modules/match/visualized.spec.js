import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// The isotope the match tab opens on. The endpoint returns an ion's isotopes in
// m/z order, so the lightest is first - the M0 of an unlabelled ion, but for an
// ion made with a labelled reagent the reagent's unlabelled remainder, a couple
// of percent of the line the ion is measured by and one mass unit below it.
//
// Derived in the store so the isotope table's marked row and the spectra chart's
// first figure cannot answer it differently; the rule itself is pinned in
// chem.spec.js, and what each view does with the answer in their own specs.

vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn(), post: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

const ionList = vi.hoisted(() => [])
const matchParams = vi.hoisted(() => ({ ui: {}, db: { mz_tolerance: 5 }, set: vi.fn() }))
vi.mock('@/stores/ui', () => ({ useUi: () => ({ chart: { clear: vi.fn() } }) }))
vi.mock('@/stores/data/modules/dataset', () => ({ useDataset: () => ({ focused: null }) }))
vi.mock('@/stores/data/modules/sample', async () => {
  const { reactive } = await import('vue')
  const store = reactive({ focused: null })
  return { useSample: () => store }
})
vi.mock('@/stores/data/modules/match', () => ({
  // load() early-returns without a collection id; the getter cases never reach it.
  useMatchCollection: () => ({ focused: { target_collection_id: 'COLLECTION' } }),
  useMatchIon: () => ({ list: ionList })
}))
vi.mock('@/stores/data/modules/match/params', () => ({
  useMatchParams: () => matchParams
}))

const { api } = await import('@/api')
const { useMatchVisualized } = await import('@/stores/data/modules/match/visualized')
const { useSample } = await import('@/stores/data/modules/sample')

/** An isotope row as the ion aggregate endpoint returns one. */
const isotope = (mz, formula) => ({
  target_isotope_id: formula,
  target_isotope_formula: formula,
  mz
})

const NITRATE = [isotope(250.0932, 'C9H16NO7-'), isotope(251.0903, '[15N]C9H16O7-')]
const BROMINE = [isotope(328.6817, 'CHBr4-'), isotope(332.6776, '[81Br]2CHBr2-')]

let store

/**
 * The formula of the isotope the tab would open on. Pinia hands back a reactive
 * proxy of the row, so the line is named rather than compared by identity.
 */
const mainFormula = () => store.isotopeMain?.target_isotope_formula

beforeEach(() => {
  setActivePinia(createPinia())
  store = useMatchVisualized()
})

// The sample mock is shared, so a store left watching it would load again at
// every later test's step.
afterEach(() => store.$dispose())

describe('match.visualized isotopeMain', () => {
  it("is a labelled ion's labelled line, not the lighter remainder", () => {
    store.ion = { target_ion_formula: 'C9H16O7^N-' }
    store.isotopes = NITRATE

    expect(mainFormula()).toBe('[15N]C9H16O7-')
  })

  it('is the lightest line of an unlabelled bromine cluster, not the tallest', () => {
    store.ion = { target_ion_formula: 'CHBr4-' }
    store.isotopes = BROMINE

    expect(mainFormula()).toBe('CHBr4-')
  })

  it('follows the ion, so switching ions does not leave the old answer', () => {
    store.ion = { target_ion_formula: 'C9H16O7^N-' }
    store.isotopes = NITRATE
    expect(mainFormula()).toBe('[15N]C9H16O7-')

    store.ion = { target_ion_formula: 'CHBr4-' }
    store.isotopes = BROMINE
    expect(mainFormula()).toBe('CHBr4-')
  })

  // The isotopes are null while a load is in flight and [] when the ion matched
  // none; neither is an isotope to open on.
  it('has no answer before the isotopes have loaded, or when there are none', () => {
    store.ion = { target_ion_formula: 'C9H16O7^N-' }
    store.isotopes = null
    expect(store.isotopeMain).toBeUndefined()

    store.isotopes = []
    expect(store.isotopeMain).toBeUndefined()
  })

  // An ion the store has not been told the formula of is read as unlabelled,
  // which for every ion but a labelled one is the same answer.
  it('reads the lightest line when no ion formula is known', () => {
    store.ion = null
    store.isotopes = NITRATE

    expect(mainFormula()).toBe('C9H16NO7-')
  })
})

// The spectra chart draws the M0 and, beside it, the selected isotope when that
// is a different line - `isotopeSelected !== isotopeList[0]`, an identity test
// between two store members. Pinia hands back a reactive proxy rather than the
// row that was assigned, so whether the two agree for one row is a question only
// a real store answers; a component spec's plain-object mock cannot pose it.
describe('match.visualized isotopeMain identity', () => {
  beforeEach(() => {
    store.ion = { target_ion_formula: 'C9H16O7^N-' }
    store.isotopes = NITRATE
  })

  it('is the same object as the selection when the M0 is what is selected', () => {
    store.isotopeSelected = store.isotopes[1]

    expect(store.isotopeSelected === store.isotopeMain).toBe(true)
  })

  it('is a different object from the selection when another line is selected', () => {
    store.isotopeSelected = store.isotopes[0]

    expect(store.isotopeSelected === store.isotopeMain).toBe(false)
  })

  // Stated, not guarded. The reads are stable whether or not the getter
  // memoises: vue caches a reactive proxy by its raw target, so re-running the
  // rule over the same rows hands back the same objects either way. Only a
  // getter that both re-evaluated and copied would fail here, and the copy alone
  // already fails the case above, so nothing reaches this one first.
  it('gives back the same object on every read', () => {
    expect(store.isotopeMain === store.isotopeMain).toBe(true)
  })
})

// The colour of an isotope is not the store's to invent: the spectra chart picks
// it when it draws the trace and writes it back onto the row. A reload refetches
// the rows, so the store carries the colour over from the rows it is replacing -
// otherwise the swatch in the rating dialog goes blank on every reload and only
// comes back once the socket has re-streamed the spectra.
describe('match.visualized isotope colours', () => {
  /** The rgb() string the spectra chart writes back onto a drawn row. */
  const TRACE_COLOR = 'rgb(31, 119, 180)'

  /**
   * Answer the next load with one ion and its isotopes. The ion carries the ids
   * `load` resolves the following reload from, so reloading needs no arguments.
   */
  const serve = (ionId, isotopes) => {
    api.http.post.mockImplementation(async (url) => {
      if (!url.endsWith('/ion')) return {}
      return {
        match_ions: [{ target_ion_id: ionId, match: { sample_item_id: 'SAMPLE' } }],
        match_isotopes: isotopes
      }
    })
  }

  /** The colour of each row, in the order the store holds them. */
  const colors = () => store.isotopes.map((row) => row.color)

  beforeEach(async () => {
    useSample().focused = { sample_item_id: 'SAMPLE', instrument: 'x' }
    await flushPromises()
    // The ids of the first load, which has no previous response to resolve from.
    store.ion = { target_ion_id: 'nitrate', match: { sample_item_id: 'SAMPLE' } }
  })

  afterEach(() => {
    useSample().focused = null
  })

  it('carries a drawn colour across a reload of the same ion', async () => {
    serve('nitrate', NITRATE)
    await store.reload()
    expect(colors()).toEqual([null, null])

    // The spectra chart draws one of the two lines and colours its row.
    store.isotopes[0].color = TRACE_COLOR

    await store.reload()

    // The drawn row keeps its colour; the undrawn one has none to keep.
    expect(colors()).toEqual([TRACE_COLOR, null])
  })

  it('starts a different ion colourless', async () => {
    serve('nitrate', NITRATE)
    await store.reload()
    store.isotopes[0].color = TRACE_COLOR

    serve('bromine', BROMINE)
    await store.reload()

    expect(colors()).toEqual([null, null])
  })

  // The early return for an ion the response carries no match for: it leaves an
  // empty list, so the next load has no colour to carry over either.
  it('keeps nothing when the ion comes back unmatched', async () => {
    serve('nitrate', NITRATE)
    await store.reload()
    store.isotopes[0].color = TRACE_COLOR

    api.http.post.mockImplementation(async () => ({ match_ions: [], match_isotopes: [] }))
    await store.reload()
    expect(store.isotopes).toEqual([])

    serve('nitrate', NITRATE)
    await store.reload()
    expect(colors()).toEqual([null, null])
  })
})

// The answers come back in any order, and the one on screen must be the focused
// sample's: a rating is saved for the focused sample.
describe('match.visualized while the samples are stepped', () => {
  const sample = useSample()
  const ION_A = { target_ion_id: 'A', target_ion_formula: 'C9H16NO7-', filter_params: {} }
  const ION_B = { target_ion_id: 'B', target_ion_formula: 'CHBr4-', filter_params: {} }

  /** The match requests not answered yet, oldest first. */
  let asked
  /** Answer the oldest request for a sample: with the ion's match, or with none. */
  const answer = async (sampleId, { matched = true } = {}) => {
    const index = asked.findIndex((request) => request.sampleId === sampleId)
    expect(index, `a request for ${sampleId}`).toBeGreaterThan(-1)
    const [{ ionId, resolve }] = asked.splice(index, 1)
    const ion = { A: ION_A, B: ION_B }[ionId]
    resolve(
      matched
        ? {
            match_ions: [{ ...ion, match: { sample_item_id: sampleId, match_score: 0.9 } }],
            match_isotopes: NITRATE
          }
        : // The read handler hands over nothing: this answer has no `data`.
          undefined
    )
    await flushPromises()
  }

  const step = async (sampleId) => {
    sample.focused = sampleId ? { sample_item_id: sampleId, instrument: 'x' } : null
    await flushPromises()
  }
  const open = (sampleId, ionId = 'A') => store.set({ sampleId, ionId, collectionId: 'COLLECTION' })
  const debounce = async () => {
    vi.advanceTimersByTime(500)
    await flushPromises()
  }
  const shown = () => [store.ion?.target_ion_id, store.ion?.match?.sample_item_id]

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    asked = []
    ionList.length = 0
    sample.focused = { sample_item_id: 'S1', instrument: 'x' }
    api.http.post.mockReset()
    api.http.post.mockImplementation((url, body) => {
      if (!url.endsWith('/ion')) return Promise.resolve({})
      const sampleId = url.split('/').at(-2)
      return new Promise((resolve) =>
        asked.push({ sampleId, ionId: body.target_ion_id, body, resolve })
      )
    })
    matchParams.set.mockClear()
  })
  afterEach(() => {
    vi.useRealTimers()
    sample.focused = null
  })

  const openOnFirst = async () => {
    open('S1')
    await debounce()
    await answer('S1')
    expect(shown()).toEqual(['A', 'S1'])
  }

  it('drops a slow answer that arrives after the next sample has answered', async () => {
    await openOnFirst()
    await step('S2')
    await step('S3')

    await answer('S3')
    expect(shown()).toEqual(['A', 'S3'])
    const drawn = store.isotopes

    await answer('S2')
    expect(shown()).toEqual(['A', 'S3'])
    expect(store.isotopes).toBe(drawn)
    expect(store.ratable).toBe(true)
  })

  it('drops a slow answer with no match, too', async () => {
    await openOnFirst()
    await step('S2')
    await step('S3')
    await answer('S3')

    await answer('S2', { matched: false })

    expect(shown()).toEqual(['A', 'S3'])
    expect(store.isotopes).toHaveLength(2)
  })

  it('shows nothing of a dropped answer while the newest is on its way', async () => {
    await openOnFirst()
    await step('S2')
    await step('S3')

    await answer('S2')

    expect(store.isotopes).toBeNull()
    expect(store.ratable).toBe(false)
  })

  it('drops a debounced set that a step has outlived', async () => {
    await openOnFirst()
    open('S1', 'B')
    await step('S2')
    await debounce()

    expect(asked.map(({ sampleId }) => sampleId)).toEqual(['S2'])
    await answer('S2')
    expect(shown()).toEqual(['A', 'S2'])
  })

  // The batch chart's click focuses a sample and sets its match in one go: the
  // step is seen after the set, which is for the sample stepped to.
  it('keeps a debounced set that is for the sample stepped to', async () => {
    await openOnFirst()
    sample.focused = { sample_item_id: 'S2', instrument: 'x' }
    open('S2', 'B')
    await flushPromises()
    await debounce()

    await answer('S2')
    await answer('S2')
    expect(shown()).toEqual(['B', 'S2'])
  })

  it('drops a debounced set with no match open, once its sample is left', async () => {
    open('S1')
    await step('S2')
    await debounce()

    expect(asked).toEqual([])
  })

  // A shared link restores its match once its sample is focused, and the sample
  // list may reload, which replaces the focused record, before it is shown.
  it('keeps a first match through a reload of its own sample', async () => {
    open('S1')
    await step('S1')
    await debounce()
    await step('S1')
    await answer('S1')

    expect(shown()).toEqual(['A', 'S1'])
  })

  it('does not open a first match whose sample was left while it loaded', async () => {
    open('S1')
    await debounce()
    await step('S2')
    await answer('S1')

    expect(store.ion).toBeNull()
  })

  it('does not open again when an answer arrives after a clear', async () => {
    await openOnFirst()
    await step('S2')
    await store.clear()
    await answer('S2')

    expect(store.ion).toBeNull()
  })

  it('drops a waiting set when told to cancel', async () => {
    open('S1')
    store.cancel()
    await debounce()

    expect(asked).toEqual([])
  })

  // A parameter moved while the next sample's match is on its way.
  it('reloads the match last asked for, not the one it replaces', async () => {
    await openOnFirst()
    store.set({ sampleId: 'S1', ionId: 'B', collectionId: 'OTHER' })
    await debounce()
    await step('S2')
    asked.length = 0

    store.reload()

    expect(asked).toHaveLength(1)
    expect(asked[0]).toMatchObject({
      sampleId: 'S2',
      body: { target_ion_id: 'B', target_collection_id: 'OTHER' }
    })
  })

  describe('to one with no match for the ion', () => {
    it('keeps the view open, without the score of the sample before', async () => {
      await openOnFirst()
      await step('S2')
      await answer('S2', { matched: false })

      expect(store.ion).toMatchObject({ ...ION_A, match: null })
      expect(store.isotopes).toEqual([])
      expect(store.ratable).toBe(false)
    })

    it('goes on following the samples', async () => {
      await openOnFirst()
      await step('S2')
      await answer('S2', { matched: false })
      await step('S3')
      await answer('S3')

      expect(shown()).toEqual(['A', 'S3'])
      expect(store.ratable).toBe(true)
    })

    it('names the ion asked for, not the one before it', async () => {
      ionList.push(ION_B)
      await openOnFirst()
      open('S1', 'B')
      await debounce()
      matchParams.set.mockClear()
      await answer('S1', { matched: false })

      expect(store.ion).toEqual({ ...ION_B, match: null })
      // Its own parameters too, or the drawer would offer to save the last ion's.
      expect(matchParams.set).toHaveBeenCalledExactlyOnceWith({ params: matchParams.db })
    })

    it('does not name the ion before it when the one asked for is not listed', async () => {
      await openOnFirst()
      open('S1', 'B')
      await debounce()
      await answer('S1', { matched: false })

      expect(store.ion).toEqual({ target_ion_id: 'B', filter_params: {}, match: null })
    })

    it('opens no view when none was open', async () => {
      open('S1')
      await debounce()
      await answer('S1', { matched: false })

      expect(store.ion).toBeNull()
    })
  })

  it("is ratable only while the match on screen is the focused sample's", async () => {
    expect(store.ratable).toBe(false)
    await openOnFirst()
    expect(store.ratable).toBe(true)

    // Another ion of the same sample: nothing is on screen until it arrives.
    open('S1', 'B')
    await debounce()
    expect(store.ratable).toBe(false)
    await answer('S1')
    expect(store.ratable).toBe(true)

    // Before the store has reacted to the step.
    sample.focused = { sample_item_id: 'S2', instrument: 'x' }
    expect(store.ratable).toBe(false)

    // No match, and then no sample: neither names one, which is not agreement.
    await flushPromises()
    await answer('S2', { matched: false })
    sample.focused = null
    expect(store.ratable).toBe(false)
  })
})
