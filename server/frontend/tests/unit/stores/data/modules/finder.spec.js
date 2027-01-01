import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'

// The finder's store (docs/dev/sample_filters_and_metadata.md, section 4.2):
// one filter, and the two requests that follow it while the pane is on screen.

const mocks = vi.hoisted(() => ({ auth: null, batch: null }))

vi.mock('@/api', () => ({ api: { http: { post: vi.fn() } } }))
vi.mock('@/lib/runtime', () => ({ runtime: { config: {} } }))
vi.mock('@/stores/auth', () => ({ useAuth: () => mocks.auth }))
vi.mock('@/stores/data/modules/batch', () => ({ useBatch: () => mocks.batch }))

import { api } from '@/api'
import { useFinder } from '@/stores/data/modules/finder'

const row = (id) => ({ sample_item_id: id, sample_item_name: `sample ${id}` })
const FACETS = { polarity: [{ value: '+', count: 2 }] }

// Each request waits for its answer, so a test can land them in any order.
let calls
const answer = (call, data) => {
  call.resolve({ data })
  return flush()
}
const flush = async () => {
  for (let i = 0; i < 5; i++) await nextTick()
}
const of = (url) => calls.filter((call) => call.url === url)
const searches = () => of('/samples/search')
const facets = () => of('/samples/facets')

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  mocks.auth = reactive({ user: { id: 1 } })
  mocks.batch = {
    createFromFilter: vi.fn(() => Promise.resolve({ batch: {}, count: 2 })),
    saveRecipe: vi.fn(() => Promise.resolve()),
    refresh: vi.fn(() => Promise.resolve())
  }
  calls = []
  api.http.post.mockImplementation(
    (url, body, config) =>
      new Promise((resolve, reject) => calls.push({ url, body, config, resolve, reject }))
  )
})

const watched = () => {
  const store = useFinder()
  store.setWatching(true)
  return store
}

describe('the requests', () => {
  it('wait for the pane, and go again each time it comes back', async () => {
    const store = useFinder()
    store.toggle('polarity', '+')
    expect(calls).toHaveLength(0)

    store.setWatching(true)
    store.setWatching(true)
    expect(calls).toHaveLength(2)

    store.setWatching(false)
    expect(calls).toHaveLength(2)
    store.setWatching(true)
    expect(calls).toHaveLength(4)
  })

  it('carry the filter, the sort and the page, and leave a failure to the pane', () => {
    const store = useFinder()
    store.toggle('polarity', '+')
    store.setWatching(true)

    const filter = { v: 1, polarity: ['+'] }
    expect(searches()[0]).toMatchObject({
      body: { filter, sort: 'datetime_utc', order: 'desc', page: 0, limit: 100 },
      config: { type: 'find_samples', errors: 'inline' }
    })
    expect(facets()[0]).toMatchObject({
      body: { filter },
      config: { type: 'find_samples', errors: 'inline' }
    })
  })

  it('fill the page, the count and the facets', async () => {
    const store = watched()
    expect(store.loaded).toBe(false)
    expect(store.pending).toBe(true)

    await answer(searches()[0], { data: [row('a'), row('b')], total: 120 })
    await answer(facets()[0], { facets: FACETS, total: 120 })

    expect(store.list.map((r) => r.sample_item_id)).toEqual(['a', 'b'])
    expect(store.total).toBe(120)
    expect(store.loaded).toBe(true)
    expect(store.pending).toBe(false)
    expect(store.facets).toEqual(FACETS)
  })

  it("keep the latest filter's answer, whichever lands last", async () => {
    const store = watched()
    store.toggle('polarity', '+')
    expect(searches()).toHaveLength(2)

    await answer(searches()[1], { data: [row('new')], total: 1 })
    await answer(facets()[1], { facets: FACETS })
    await answer(searches()[0], { data: [row('old')], total: 9 })
    await answer(facets()[0], { facets: {} })

    expect(store.list.map((r) => r.sample_item_id)).toEqual(['new'])
    expect(store.total).toBe(1)
    expect(store.facets).toEqual(FACETS)
  })

  it('are still out when an older one lands', async () => {
    const store = watched()
    store.toggle('polarity', '+')

    await answer(searches()[0], { data: [row('old')], total: 9 })

    expect(store.pending).toBe(true)
    expect(store.list).toEqual([])
  })

  it('say what they failed with, and forget it with the next answer', async () => {
    const store = watched()
    const [search, count] = [new Error('search'), new Error('facets')]
    searches()[0].reject(search)
    facets()[0].reject(count)
    await flush()

    expect(store.loadError).toBe(search)
    expect(store.facetsError).toBe(count)
    expect(store.pending).toBe(false)

    store.refresh()
    await answer(searches()[1], { data: [], total: 0 })
    await answer(facets()[1], { facets: FACETS })
    expect(store.loadError).toBeNull()
    expect(store.facetsError).toBeNull()
  })

  it('say nothing of a failure the next request overtook', async () => {
    const store = watched()
    store.toggle('polarity', '+')
    searches()[0].reject(new Error('old'))
    facets()[0].reject(new Error('old'))
    await flush()

    expect(store.loadError).toBeNull()
    expect(store.facetsError).toBeNull()
    expect(store.pending).toBe(true)
  })

  it('leave the page as it is for a reload nobody asked for', () => {
    const store = useFinder()
    store.load({ background: true })
    expect(store.pending).toBe(false)
    store.load()
    expect(store.pending).toBe(true)
  })
})

describe('the filter', () => {
  it('goes back to the first page with nothing selected', () => {
    const store = watched()
    store.setPage({ first: 100, rows: 100 })
    store.selected = [row('a')]

    store.toggle('instrument', 'orbi')

    expect(store.first).toBe(0)
    expect(store.selected).toEqual([])
    expect(searches().at(-1).body).toMatchObject({
      filter: { v: 1, instrument: ['orbi'] },
      page: 0
    })
  })

  it('is kept in its normal form, and asks for nothing where it is the same', () => {
    const store = watched()
    store.setFilter({ v: 1, instrument: ['Orbi B', 'orbi a'], status: ['x'] })
    expect(store.filter).toEqual({ v: 1, instrument: ['orbi a', 'orbi b'] })
    expect(calls).toHaveLength(4)

    store.setFilter({ v: 1, instrument: ['orbi a', 'ORBI B'] })
    expect(calls).toHaveLength(4)
  })

  it('takes a range, and drops it, and is dropped whole', () => {
    const store = useFinder()
    store.toggle('polarity', '+')
    expect(store.filtered).toBe(true)

    const range = { from: '2026-01-05T00:00:00Z', to: '2026-01-06T00:00:00Z' }
    store.setRange(range)
    expect(store.filter).toEqual({ v: 1, datetime_utc: range, polarity: ['+'] })
    store.setRange(null)
    expect(store.filter).toEqual({ v: 1, polarity: ['+'] })

    store.clear()
    expect(store.filter).toEqual({ v: 1 })
    expect(store.filtered).toBe(false)
  })

  it('reads a null, a link with no filter, as everything', () => {
    const store = useFinder()
    store.toggle('polarity', '+')
    store.setFilter(null)
    expect(store.filter).toEqual({ v: 1 })
  })
})

describe('the page', () => {
  it('asks for another page with its rows, and counts the facets only once', () => {
    const store = watched()
    store.selected = [row('a')]

    store.setPage({ first: 100, rows: 50 })

    expect(searches().at(-1).body).toMatchObject({ page: 2, limit: 50 })
    expect(store.selected).toEqual([])
    expect(facets()).toHaveLength(1)
  })

  it('asks for nothing for the event the table sends as it mounts', () => {
    const store = watched()
    store.setPage({ first: 0, rows: 100 })
    expect(searches()).toHaveLength(1)
  })

  it('sorts from the first page, and by time again when the sort is taken off', () => {
    const store = watched()
    store.setPage({ first: 100, rows: 100 })
    store.selected = [row('a')]

    store.setSort({ sortField: 'instrument', sortOrder: 1 })
    expect(searches().at(-1).body).toMatchObject({ sort: 'instrument', order: 'asc', page: 0 })
    expect(store.selected).toEqual([])

    store.setSort({ sortField: null, sortOrder: null })
    expect(searches().at(-1).body).toMatchObject({ sort: 'datetime_utc', order: 'desc' })
    // What the table marks as sorted is what was asked for.
    expect([store.sortField, store.sortOrder]).toEqual(['datetime_utc', -1])
  })
})

describe('the two actions', () => {
  it('create a batch from the filter, never from the samples on screen', async () => {
    const store = useFinder()
    store.toggle('polarity', '+')

    const made = await store.createBatch({ dataset_id: 'd1', sample_batch_name: 'Night' })

    expect(mocks.batch.createFromFilter).toHaveBeenCalledWith({
      filter: { v: 1, polarity: ['+'] },
      dataset_id: 'd1',
      sample_batch_name: 'Night'
    })
    expect(made.count).toBe(2)
  })

  it('give the batch the filter, then refresh it from it', async () => {
    const store = useFinder()
    store.toggle('polarity', '+')
    let saved
    mocks.batch.saveRecipe.mockImplementation(() => new Promise((resolve) => (saved = resolve)))

    const added = store.addToBatch({
      sample_batch_id: 'b1',
      source_filter: { filter: { v: 1, polarity: ['-'] } }
    })
    expect(mocks.batch.saveRecipe).toHaveBeenCalledWith({
      sample_batch_id: 'b1',
      filter: { v: 1, polarity: ['+'] }
    })
    // The refresh runs the recipe, so it waits for it.
    await flush()
    expect(mocks.batch.refresh).not.toHaveBeenCalled()

    saved()
    await added
    expect(mocks.batch.refresh).toHaveBeenCalledWith({ sample_batch_id: 'b1' })
  })

  it('give a batch with no recipe one', async () => {
    const store = useFinder()
    await store.addToBatch({ sample_batch_id: 'b1', source_filter: null })
    expect(mocks.batch.saveRecipe).toHaveBeenCalledWith({
      sample_batch_id: 'b1',
      filter: { v: 1 }
    })
  })

  it('only refresh a batch that has the filter already', async () => {
    const store = useFinder()
    store.setFilter({ v: 1, instrument: ['orbi'] })
    await store.addToBatch({
      sample_batch_id: 'b1',
      source_filter: { filter: { v: 1, instrument: ['orbi'] } }
    })
    expect(mocks.batch.saveRecipe).not.toHaveBeenCalled()
    expect(mocks.batch.refresh).toHaveBeenCalledTimes(1)
  })

  it('refresh nothing when the recipe was refused', async () => {
    mocks.batch.saveRecipe.mockRejectedValue(new Error('locked'))
    await expect(useFinder().addToBatch({ sample_batch_id: 'b1' })).rejects.toThrow('locked')
    expect(mocks.batch.refresh).not.toHaveBeenCalled()
  })

  // The filter goes first, so a refused refresh would leave the batch with one
  // whose samples were never added.
  const OWN = { v: 1, polarity: ['-'] }
  const saved = () => mocks.batch.saveRecipe.mock.calls.map(([recipe]) => recipe)
  const failing = async (source_filter, response) => {
    const store = useFinder()
    store.toggle('polarity', '+')
    const thrown = Object.assign(new Error('not added'), { response })
    mocks.batch.refresh.mockRejectedValue(thrown)
    const failure = await store
      .addToBatch({ sample_batch_id: 'b1', source_filter })
      .catch((error) => error)
    expect(failure).toBe(thrown)
    return failure
  }

  describe('when the refresh is refused', () => {
    const refused = (source_filter) => failing(source_filter, { status: 409 })

    it('give the batch its own filter back', async () => {
      const failure = await refused({ filter: OWN })
      expect(saved()).toEqual([
        { sample_batch_id: 'b1', filter: { v: 1, polarity: ['+'] } },
        { sample_batch_id: 'b1', filter: OWN }
      ])
      expect(failure.filterKept).toBe(false)
    })

    it('say the batch kept this one where its own did not go back', async () => {
      mocks.batch.saveRecipe
        .mockResolvedValueOnce()
        .mockRejectedValueOnce(new Error('out of reach'))
      expect((await refused({ filter: OWN })).filterKept).toBe(true)
    })

    it('say so where the batch had none to give back', async () => {
      expect((await refused(null)).filterKept).toBe(true)
      expect(saved()).toHaveLength(1)
    })

    it('leave a batch that has this filter already as it is', async () => {
      const failure = await refused({ filter: { v: 1, polarity: ['+'] } })
      expect(saved()).toEqual([])
      expect(failure.filterKept).toBeUndefined()
    })
  })

  // The server may have taken the refresh, and its samples then arrive: the
  // filter that finds them stays with them.
  it.each([
    ['no answer', undefined],
    ['a fault', { status: 502 }]
  ])('leave the batch this filter where the refresh ends in %s', async (_, response) => {
    const failure = await failing({ filter: OWN }, response)
    expect(saved()).toEqual([{ sample_batch_id: 'b1', filter: { v: 1, polarity: ['+'] } }])
    expect(failure.filterKept).toBe(true)
  })
})

describe('signing out', () => {
  it('leaves nothing of what was looked for or found', async () => {
    const store = watched()
    store.toggle('polarity', '+')
    await answer(searches()[1], { data: [row('a')], total: 120 })
    await answer(facets()[1], { facets: FACETS })
    store.setPage({ first: 100, rows: 100 })
    store.selected = [row('a')]
    store.load()
    store.refresh()

    mocks.auth.user = null
    await flush()

    expect(store.filter).toEqual({ v: 1 })
    expect(store.list).toEqual([])
    expect(store.selected).toEqual([])
    expect(store.facets).toBeNull()
    expect(store.first).toBe(0)
    expect(store.total).toBe(0)
    expect(store.loaded).toBe(false)
    expect(store.pending).toBe(false)

    // An answer still on its way is the last person's.
    await answer(searches().at(-1), { data: [row('late')], total: 1 })
    await answer(facets().at(-1), { facets: FACETS })
    expect(store.list).toEqual([])
    expect(store.facets).toBeNull()
  })

  it('leaves no failure either, and signing in changes nothing', async () => {
    const store = watched()
    searches()[0].reject(new Error('search'))
    facets()[0].reject(new Error('facets'))
    await flush()
    mocks.auth.user = null
    await flush()
    expect(store.loadError).toBeNull()
    expect(store.facetsError).toBeNull()

    store.toggle('polarity', '+')
    mocks.auth.user = { id: 2 }
    await flush()
    expect(store.filter).toEqual({ v: 1, polarity: ['+'] })
  })
})
