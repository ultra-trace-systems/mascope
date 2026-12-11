import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// Removing an ion's instrument params reloads the visualization. Both stores are
// real here: the point is how the params store sequences that reload, which a
// mocked visualization store could not get wrong.

vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn(), post: vi.fn(), patch: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

vi.mock('@/stores/ui', () => ({ useUi: () => ({ chart: { clear: vi.fn() } }) }))
// The params store loads its defaults on login: the callbacks it registers are
// kept here so a test can log in.
const loginCallbacks = vi.hoisted(() => [])
vi.mock('@/stores/auth', () => ({
  useAuth: () => ({ onLogin: (callback) => loginCallbacks.push(callback) })
}))
vi.mock('@/stores/data/modules/dataset', () => ({ useDataset: () => ({ focused: null }) }))
vi.mock('@/stores/data/modules/sample', async () => {
  const { reactive } = await import('vue')
  const store = reactive({ focused: null })
  return { useSample: () => store }
})
vi.mock('@/stores/data/modules/match', () => ({
  useMatchCollection: () => ({ focused: { target_collection_id: 'COLLECTION' } }),
  useMatchIon: () => ({ list: [] })
}))

const { api } = await import('@/api')
const { useMatchParams } = await import('@/stores/data/modules/match/params')
const { useMatchVisualized } = await import('@/stores/data/modules/match/visualized')
const { useSample } = await import('@/stores/data/modules/sample')

// One focused sample for the whole file, set before any store exists: the
// visualization stores watch it, so changing it would start a reload in the
// stores of every earlier test as well.
const INSTRUMENT = 'orbitrap-x'
useSample().focused = { sample_item_id: 'SAMPLE', instrument: INSTRUMENT, instrument_type: 'orbi' }

const isotope = (mz, id) => ({ target_isotope_id: id, mz })
const NITRATE = [isotope(250.0932, 'nitrate-m0'), isotope(251.0903, 'nitrate-15n')]

/** The rgb() string the spectra chart writes back onto a drawn row. */
const TRACE_COLOR = 'rgb(31, 119, 180)'

/** The aggregate calls only - the visualization store also POSTs ion_focus. */
const aggregateCalls = () => api.http.post.mock.calls.filter(([url]) => url.endsWith('/ion')).length

let params
let visualized

beforeEach(() => {
  vi.clearAllMocks()
  loginCallbacks.length = 0
  setActivePinia(createPinia())
  params = useMatchParams()
  visualized = useMatchVisualized()

  api.http.patch.mockResolvedValue({})
  api.http.post.mockImplementation(async (url) => {
    if (!url.endsWith('/ion')) return {}
    return {
      match_ions: [
        { target_ion_id: 'nitrate', match: { sample_item_id: 'SAMPLE' }, filter_params: {} }
      ],
      match_isotopes: NITRATE
    }
  })

  visualized.ion = {
    target_ion_id: 'nitrate',
    match: { sample_item_id: 'SAMPLE' },
    filter_params: {}
  }
})

describe('match.params remove', () => {
  beforeEach(async () => {
    // The params the tab opens with, then a first load and the colour the
    // spectra chart writes onto a drawn row.
    params.set()
    await visualized.reload()
    visualized.isotopes[0].color = TRACE_COLOR
    api.http.post.mockClear()
  })

  it('reloads the visualization once', async () => {
    await params.remove()

    // Two overlapping loads would each refetch and restream the spectra, and the
    // later one would be the one whose rows land.
    expect(aggregateCalls()).toBe(1)
  })

  it('leaves the drawn colour on the isotope', async () => {
    await params.remove()

    expect(visualized.isotopes.map((row) => row.color)).toEqual([TRACE_COLOR, null])
  })
})

describe('match.params sends the keys /api/params gives', () => {
  // What /api/params answers for an Orbitrap, and an ion whose stored set for
  // the instrument holds a key the server no longer takes.
  const ORBI_DEFAULTS = {
    possible_match_threshold: 0.7,
    probable_match_threshold: 0.8,
    mz_tolerance: 5,
    isotope_ratio_tolerance: 0.2,
    peak_min_intensity: 0,
    isotope_abundance_threshold: 1e-5
  }
  const STORED = { mz_tolerance: 3, min_isotope_correlation: 0.5 }

  beforeEach(async () => {
    api.http.get.mockResolvedValue({
      data: { data: { params: { match: { orbi: ORBI_DEFAULTS } } } }
    })
    loginCallbacks.forEach((callback) => callback())
    await vi.waitFor(() => expect(params.typeDefaults).toEqual(ORBI_DEFAULTS))
    visualized.ion.filter_params = { [INSTRUMENT]: STORED }
  })

  it('leaves a stored key the defaults lack out of the stored set', () => {
    expect(params.db).toEqual({ ...ORBI_DEFAULTS, mz_tolerance: 3 })
  })

  it('leaves it out of the set the aggregate is asked with', async () => {
    params.set({ params: params.db })
    await visualized.reload()

    const [, body] = api.http.post.mock.calls.find(([url]) => url.endsWith('/ion'))
    expect(body.match_params).toEqual({ ...ORBI_DEFAULTS, mz_tolerance: 3 })
  })

  it('leaves it out of the set it saves, even when handed it directly', async () => {
    params.set({ params: { ...ORBI_DEFAULTS, ...STORED } })
    await params.save()

    const [, body] = api.http.patch.mock.calls[0]
    expect(body.match_params).toEqual({ [INSTRUMENT]: { ...ORBI_DEFAULTS, mz_tolerance: 3 } })
  })
})

describe('match.params before the defaults have loaded', () => {
  it('passes the params as they are: there is nothing to check them against', () => {
    params.set({ params: { mz_tolerance: 3, min_isotope_correlation: 0.5 } })

    expect(params.ui).toEqual({ mz_tolerance: 3, min_isotope_correlation: 0.5 })
  })
})

describe('match.params uiCategory', () => {
  // The Match tab's category must agree with the server's, which counts a
  // score at or above a threshold as reaching it.
  const THRESHOLDS = { possible_match_threshold: 0.5, probable_match_threshold: 0.75 }
  const category = (match_score) => params.uiCategory({ match_score, match_category: 7 })

  beforeEach(() => {
    params.set({ params: THRESHOLDS })
  })

  it('counts a score equal to the possible threshold as possible', () => {
    expect(category(0.5)).toBe(1)
  })

  it('counts a score equal to the probable threshold as probable', () => {
    expect(category(0.75)).toBe(2)
  })

  it('puts a score just below a threshold one step lower', () => {
    expect(category(0.4999)).toBe(0)
    expect(category(0.7499)).toBe(1)
  })

  it('puts a record with no score below, even under thresholds of 0', () => {
    params.set({ params: { possible_match_threshold: 0, probable_match_threshold: 0 } })

    expect(category(null)).toBe(0)
    expect(category(undefined)).toBe(0)
    expect(params.uiCategory({ match_category: 2 })).toBe(0)
  })

  it('reads a score of 0 as possible under a possible threshold of 0', () => {
    params.set({ params: { possible_match_threshold: 0, probable_match_threshold: 0.75 } })

    expect(category(0)).toBe(1)
  })

  it("returns the record's own category before any UI params are set", () => {
    params.ui = undefined

    expect(params.uiCategory({ match_score: 0.9, match_category: 1 })).toBe(1)
  })
})
