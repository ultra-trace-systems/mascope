import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick, reactive } from 'vue'
import axios from 'axios'

// The Raw files list filters by processing status on the server, so the
// filter spans every page rather than narrowing the one on screen. FastAPI
// reads a list from a repeated key (`processing_status=a&processing_status=b`),
// not from axios's default `processing_status[]=a`.

vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

vi.mock('@/lib/runtime', () => ({ runtime: { config: {} } }))

// Reactive, because the store watches the focused instrument: the rooms it
// holds and the events it acts on both follow it, and "no instrument" is a
// state of its own rather than the absence of one.
const focus = vi.fn()
const instrumentStore = vi.hoisted(() => ({ state: null }))
vi.mock('@/stores/data/modules/instrument', () => ({
  useInstrument: () => instrumentStore.state
}))

const INSTRUMENTS = [{ instrument: 'Orbi-1' }, { instrument: 'Tof-2' }]

let api
let useAcquisition

beforeEach(async () => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  instrumentStore.state = reactive({
    focused: { instrument: 'Orbi-1' },
    list: [...INSTRUMENTS],
    focus
  })
  ;({ api } = await import('@/api'))
  api.http.get.mockResolvedValue({ data: { data: [], results: 0 } })
  ;({ useAcquisition } = await import('@/stores/data/modules/acquisition'))
})

const lastRequest = () => api.http.get.mock.calls.at(-1)

describe('acquisition store: processing status filter', () => {
  it('asks the server for the chosen statuses, from the first page', async () => {
    const store = useAcquisition()
    store.first = 200

    store.processingStatus = ['needs_chemistry', 'failed']
    await nextTick()

    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files/recent')
    expect(config.params.processing_status).toEqual(['needs_chemistry', 'failed'])
    expect(config.params.page).toBe(0)
    expect(store.first).toBe(0)
  })

  it('sends a list the way the API reads one', async () => {
    const store = useAcquisition()

    store.processingStatus = ['needs_chemistry', 'failed']
    await nextTick()

    const [url, config] = lastRequest()
    const uri = axios.getUri({
      url,
      params: config.params,
      paramsSerializer: config.paramsSerializer
    })
    expect(uri).toContain('processing_status=needs_chemistry&processing_status=failed')
  })

  it('filters a date range too', async () => {
    const store = useAcquisition()
    store.processingStatus = ['done']
    await nextTick()

    store.time.range.min = new Date('2026-09-01T00:00:00Z')
    await nextTick()

    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files')
    expect(config.params.processing_status).toEqual(['done'])
  })

  it('sends no status at all when any status will do', async () => {
    const store = useAcquisition()
    store.processingStatus = ['done']
    await nextTick()

    store.processingStatus = null
    await nextTick()

    const [, config] = lastRequest()
    expect(config.params.processing_status).toBeUndefined()
  })

  it('is cleared with the other filters', async () => {
    const store = useAcquisition()
    store.processingStatus = ['failed']
    await nextTick()

    store.resetFilters()

    expect(store.processingStatus).toBe(null)
  })
})

describe('acquisition store: the look-back of a status filter', () => {
  it('goes by when the status was recorded while a status is chosen', async () => {
    const store = useAcquisition()

    store.processingStatus = ['failed']
    await nextTick()
    expect(lastRequest()[1].params.recent_by).toBe('processing')

    store.processingStatus = null
    await nextTick()
    expect(lastRequest()[1].params.recent_by).toBeUndefined()
  })

  it('sends one request when Clear filters changes the time and the status', async () => {
    const store = useAcquisition()
    store.processingStatus = ['failed']
    store.time.mode = 'Last 7 days'
    await nextTick()
    api.http.get.mockClear()

    store.resetFilters()
    await nextTick()

    expect(api.http.get).toHaveBeenCalledTimes(1)
  })
})

// The list opens on a week unless the deployment says otherwise, and All time
// is a range of its own: the range route with neither end.
describe('acquisition store: the time range', () => {
  it('opens on the last 7 days when the deployment configures nothing', async () => {
    const store = useAcquisition()
    expect(store.time.mode).toBe('Last 7 days')

    await store.load()

    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files/recent')
    expect(config.params.days).toBe(7)
  })

  it('opens on the range the deployment configures instead', async () => {
    const { runtime } = await import('@/lib/runtime')
    runtime.config.acquisition_filter = 'Last 24 hours'
    try {
      const store = useAcquisition()
      expect(store.time.mode).toBe('Last 24 hours')

      await store.load()
      expect(lastRequest()[1].params.days).toBe(1)
    } finally {
      delete runtime.config.acquisition_filter
    }
  })

  // Any `Last N days` reads, not only the five presets: it is what a
  // deployment may have configured before the presets were fixed.
  it('reads a configured look-back that is not a preset', async () => {
    const { runtime } = await import('@/lib/runtime')
    runtime.config.acquisition_filter = 'Last 14 days'
    try {
      const store = useAcquisition()
      expect(store.time.mode).toBe('Last 14 days')

      await store.load()
      expect(lastRequest()[0]).toBe('/sample/files/recent')
      expect(lastRequest()[1].params.days).toBe(14)
    } finally {
      delete runtime.config.acquisition_filter
    }
  })

  // A string that names no range would send no request at all, or the recent
  // route's own one-day default under a label that says otherwise.
  it('falls back to the default on a configured string it cannot read', async () => {
    const { runtime } = await import('@/lib/runtime')
    runtime.config.acquisition_filter = 'all time'
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    try {
      const store = useAcquisition()
      expect(store.time.mode).toBe('Last 7 days')
      expect(warn.mock.calls.flat().join(' ')).toContain("'all time'")

      await store.load()
      expect(lastRequest()[1].params.days).toBe(7)
    } finally {
      delete runtime.config.acquisition_filter
      warn.mockRestore()
    }
  })

  it('asks for every file under All time, through the range route with no bounds', async () => {
    const store = useAcquisition()
    store.processingStatus = ['done']
    await nextTick()
    api.http.get.mockClear()

    store.setTimeMode('All time')
    await nextTick()

    expect(api.http.get).toHaveBeenCalledTimes(1)
    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files')
    expect(config.params.datetime_min).toBeUndefined()
    expect(config.params.datetime_max).toBeUndefined()
    // The other filters still apply.
    expect(config.params.processing_status).toEqual(['done'])
    expect(config.params.page).toBe(0)
  })

  // The pickers go on showing the ends of a date range a preset replaced, and
  // editing either would bring the range back; a preset chosen through the
  // store drops both ends with it.
  it('leaves an explicit date range behind when a preset is chosen', async () => {
    const store = useAcquisition()
    store.time.range.min = new Date('2026-09-01T00:00:00Z')
    store.time.range.max = new Date('2026-09-30T00:00:00Z')
    await nextTick()
    expect(store.time.mode).toBe('range')
    api.http.get.mockClear()

    // Not the default, so that this proves the preset chosen was kept.
    store.setTimeMode('Last 90 days')
    await nextTick()

    expect(store.time.mode).toBe('Last 90 days')
    expect(store.time.range.min).toBeNull()
    expect(store.time.range.max).toBeNull()
    expect(api.http.get).toHaveBeenCalledTimes(1)
    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files/recent')
    expect(config.params.days).toBe(90)
  })

  it('falls back to the default preset when both ends of a range are cleared', async () => {
    const store = useAcquisition()
    store.time.range.min = new Date('2026-09-01T00:00:00Z')
    await nextTick()

    store.time.range.min = null
    await nextTick()

    expect(store.time.mode).toBe('Last 7 days')
  })

  it('goes back to the default preset with the other filters', async () => {
    const store = useAcquisition()
    store.setTimeMode('All time')
    await nextTick()

    store.resetFilters()

    expect(store.time.mode).toBe('Last 7 days')
  })
})

const handler = (event) => api.socket.on.mock.calls.find(([name]) => name === event)[1]
const row = (id, status) => ({
  sample_file_id: id,
  instrument: 'Orbi-1',
  processing_status: status
})
const answer = (...rows) => ({ data: { data: rows, results: rows.length } })

// The debounce behind a server-event refresh, with room to spare.
const RELOAD_WAIT_AND_SOME_MS = 400

// The pane has to tell an empty answer from no answer yet, and from a request
// that failed: only the first earns the empty state and its offer to widen
// the range.
describe('acquisition store: whether the list has an answer', () => {
  it('starts with none, and is pending while a request is out', async () => {
    const store = useAcquisition()
    expect(store.loaded).toBe(false)
    expect(store.pending).toBe(false)
    expect(store.loadError).toBeNull()

    let settle
    api.http.get.mockImplementationOnce(() => new Promise((resolve) => (settle = resolve)))
    const loading = store.load()
    expect(store.pending).toBe(true)

    settle(answer(row('sf-1', 'done')))
    await loading
    expect(store.pending).toBe(false)
    expect(store.loaded).toBe(true)
    expect(store.loadError).toBeNull()
  })

  it('is not loaded after a first request that failed, until one succeeds', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const store = useAcquisition()
    api.http.get.mockRejectedValueOnce(new Error('offline'))

    await store.load()
    expect(store.loaded).toBe(false)
    expect(store.pending).toBe(false)
    expect(store.loadError).toBeInstanceOf(Error)

    api.http.get.mockResolvedValueOnce(answer())
    await store.load()
    expect(store.loaded).toBe(true)
    expect(store.loadError).toBeNull()
    error.mockRestore()
  })

  it('keeps the list it has and says why when a later request fails', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const store = useAcquisition()
    api.http.get.mockResolvedValueOnce(answer(row('sf-1', 'done')))
    await store.load()

    api.http.get.mockRejectedValueOnce(new Error('offline'))
    await store.load()

    expect(store.loadError).toBeInstanceOf(Error)
    expect(store.loaded).toBe(true)
    expect(store.list).toHaveLength(1)
    error.mockRestore()
  })

  // The range route fails the same way as the recent one: under All time or a
  // date range a failure must still end in the error, not in a spinner that
  // never goes.
  it('says why a range load failed too', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    const store = useAcquisition()
    store.setTimeMode('All time')
    await nextTick()

    api.http.get.mockRejectedValueOnce(new Error('offline'))
    await store.load()
    expect(lastRequest()[0]).toBe('/sample/files')
    expect(store.loadError).toBeInstanceOf(Error)
    expect(store.pending).toBe(false)

    store.time.range.min = new Date('2026-09-01T00:00:00Z')
    await nextTick()
    api.http.get.mockRejectedValueOnce(new Error('offline'))
    await store.load()
    expect(store.loadError).toBeInstanceOf(Error)
    error.mockRestore()
  })

  // A refresh a server event asks for leaves `pending` down: the list stays
  // on screen as it is until the answer replaces it, where an empty list
  // would otherwise flicker into a spinner on every file arriving outside
  // the range.
  it('is not pending during a refresh a server event asked for', async () => {
    vi.useFakeTimers()
    try {
      const store = useAcquisition()
      api.http.get.mockResolvedValueOnce(answer())
      await store.load()
      expect(store.loaded).toBe(true)
      api.http.get.mockClear()

      handler('acquisition_created')({ record: { instrument: 'Orbi-1' } })
      vi.advanceTimersByTime(RELOAD_WAIT_AND_SOME_MS)
      expect(api.http.get).toHaveBeenCalledTimes(1)
      expect(store.pending).toBe(false)

      handler('acquisition_deleted')({ record_id: 'sf-gone' })
      expect(api.http.get).toHaveBeenCalledTimes(2)
      expect(store.pending).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('is pending during a load the user asked for', async () => {
    const store = useAcquisition()
    let settle
    api.http.get.mockImplementationOnce(() => new Promise((resolve) => (settle = resolve)))

    const loading = store.load()
    expect(store.pending).toBe(true)

    settle(answer())
    await loading
    expect(store.pending).toBe(false)
  })
})

describe('acquisition store: loading and live updates', () => {
  it('keeps the answer of the latest request when an earlier one lands last', async () => {
    const store = useAcquisition()
    let answerEarlier
    api.http.get
      .mockImplementationOnce(() => new Promise((resolve) => (answerEarlier = resolve)))
      .mockResolvedValueOnce(answer(row('sf-new', 'done')))

    const earlier = store.load()
    await store.load()
    answerEarlier(answer(row('sf-old', 'done')))
    await earlier

    expect(store.list.map((f) => f.sample_file_id)).toEqual(['sf-new'])
  })

  it('applies an update that arrived during a load on top of its answer', async () => {
    const store = useAcquisition()
    let answerLoad
    api.http.get.mockImplementationOnce(() => new Promise((resolve) => (answerLoad = resolve)))

    const loading = store.load()
    handler('acquisition_updated')({
      record_id: 'sf-1',
      record: row('sf-1', 'needs_chemistry')
    })
    answerLoad(answer(row('sf-1', 'converted')))
    await loading

    expect(store.list[0].processing_status).toBe('needs_chemistry')
  })

  it('reloads when an update moves a listed file out of the status filter', async () => {
    vi.useFakeTimers()
    try {
      const store = useAcquisition()
      store.processingStatus = ['converted', 'queued', 'bound', 'calibrated']
      await nextTick()
      store.list = [row('sf-1', 'bound')]
      api.http.get.mockClear()

      handler('acquisition_updated')({ record_id: 'sf-1', record: row('sf-1', 'done') })
      handler('acquisition_updated')({ record_id: 'sf-1', record: row('sf-1', 'done') })

      expect(store.list[0].processing_status).toBe('bound')
      vi.advanceTimersByTime(300)
      expect(api.http.get).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('reloads when an update brings a file into the status filter', async () => {
    vi.useFakeTimers()
    try {
      const store = useAcquisition()
      store.processingStatus = ['failed']
      await nextTick()
      api.http.get.mockClear()

      handler('acquisition_updated')({ record_id: 'sf-2', record: row('sf-2', 'failed') })
      vi.advanceTimersByTime(300)

      expect(api.http.get).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves the list alone for a file it does not show when no status is chosen', async () => {
    vi.useFakeTimers()
    try {
      useAcquisition()
      api.http.get.mockClear()

      handler('acquisition_updated')({ record_id: 'sf-3', record: row('sf-3', 'failed') })
      vi.advanceTimersByTime(300)

      expect(api.http.get).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })
})

// Each row of the list carries the samples the reader can open of the file,
// counted for them by the list route. An update is the bare file broadcast to
// the instrument's room, with no count (docs/dev/raw_file_sample_links.md,
// section 4.5).
describe("acquisition store: a row's sample count across live updates", () => {
  const counted = (id, status, count) => ({ ...row(id, status), sample_item_count: count })

  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('keeps the count, and reloads nothing, when the status stays', async () => {
    const store = useAcquisition()
    await vi.runAllTimersAsync()
    store.list = [counted('sf-1', 'calibrated', 2)]
    api.http.get.mockClear()

    handler('acquisition_updated')({
      record_id: 'sf-1',
      record: { ...row('sf-1', 'calibrated'), processing_detail: 'more' }
    })
    vi.advanceTimersByTime(RELOAD_WAIT_AND_SOME_MS)

    expect(store.list[0].processing_detail).toBe('more')
    expect(store.list[0].sample_item_count).toBe(2)
    expect(api.http.get).not.toHaveBeenCalled()
  })

  // Binding makes a file's samples and re-processing deletes them, and both
  // change its status: the page is reloaded in the background for the new
  // count, which the reload's answer brings.
  it('keeps the count until a reload brings the new one, when the status changes', async () => {
    const store = useAcquisition()
    await vi.runAllTimersAsync()
    store.list = [counted('sf-1', 'converted', 0)]
    api.http.get.mockClear()
    api.http.get.mockResolvedValue(answer(counted('sf-1', 'bound', 2)))

    handler('acquisition_updated')({ record_id: 'sf-1', record: row('sf-1', 'bound') })

    expect(store.list[0].processing_status).toBe('bound')
    expect(store.list[0].sample_item_count).toBe(0)
    expect(store.pending).toBe(false)
    await vi.advanceTimersByTimeAsync(RELOAD_WAIT_AND_SOME_MS)

    expect(api.http.get).toHaveBeenCalledTimes(1)
    expect(store.pending).toBe(false)
    expect(store.list[0].sample_item_count).toBe(2)
  })

  it('takes a count the update does carry', async () => {
    const store = useAcquisition()
    await vi.runAllTimersAsync()
    store.list = [counted('sf-1', 'done', 2)]

    handler('acquisition_updated')({ record_id: 'sf-1', record: counted('sf-1', 'done', 3) })

    expect(store.list[0].sample_item_count).toBe(3)
  })
})

describe('acquisition store: opening the files a notification names', () => {
  it('shows one status of one instrument since a time, with the page filters cleared', async () => {
    const store = useAcquisition()
    store.search = 'blank'
    store.polarity = '+'

    store.showFiles({
      instrument: 'Orbi-1',
      status: 'failed',
      since: new Date('2026-09-20T07:59:00Z')
    })
    await nextTick()

    expect(focus).toHaveBeenCalledWith({ instrument: 'Orbi-1' })
    expect(store.search).toBe('')
    expect(store.polarity).toBe('')
    expect(store.processingStatus).toEqual(['failed'])
    expect(store.time.mode).toBe('range')
    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files')
    expect(config.params.processing_status).toEqual(['failed'])
    expect(config.params.datetime_min).toBe('2026-09-20T07:59:00.000Z')
  })

  it('clears the page filters with the others', () => {
    const store = useAcquisition()
    store.search = 'blank'
    store.polarity = '-'

    store.resetFilters()

    expect(store.search).toBe('')
    expect(store.polarity).toBe('')
  })
})

// Listing every instrument at once is the store's unfocused state, not a
// filter value. Two things follow from it: the request carries no instrument,
// and the socket rooms are every instrument's rather than one - acquisition
// events are emitted into the room named after the file's own instrument, so
// a list spanning them all has to hold them all or it never hears of a new
// file. The rooms are held only while the list is on screen.
describe('acquisition store: all instruments', () => {
  const rooms = () => new Set(api.socket.addSubscription.mock.calls.map(([room]) => room))
  const dropped = () => new Set(api.socket.removeSubscription.mock.calls.map(([room]) => room))
  const handler = (event) => api.socket.on.mock.calls.find(([name]) => name === event)?.[1]

  // The reloads these events cause are debounced, so the clock is ours.
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  // Watching is what the Raw files pane reports; nothing is subscribed until
  // it does, and the initial load is not what these tests are counting.
  const watching = async (store) => {
    store.setWatching(true)
    await nextTick()
    api.http.get.mockClear()
    return store
  }

  // Unfocusing reloads by itself - the list is a different list now. Clearing
  // here keeps that load from standing in for the one a test is looking for.
  const showAll = async () => {
    instrumentStore.state.focused = null
    await nextTick()
    api.http.get.mockClear()
  }

  it('subscribes to nothing until the list is on screen', () => {
    useAcquisition()

    expect(rooms()).toEqual(new Set())
  })

  it('holds only the focused instrument room while one is focused', async () => {
    const store = useAcquisition()
    store.setWatching(true)
    await nextTick()

    expect(rooms()).toEqual(new Set(['Orbi-1']))
  })

  it('holds every instrument room with none focused', async () => {
    await watching(useAcquisition())
    await showAll()

    expect(rooms()).toEqual(new Set(['Orbi-1', 'Tof-2']))
    // Orbi-1 is still listed, so it is not dropped and resubscribed.
    expect(dropped()).toEqual(new Set())
  })

  // The list names every instrument and marks the ones the user has no access
  // to; the server refuses their rooms, so asking only earns a refusal.
  it('holds no room for an instrument the user has no access to', async () => {
    instrumentStore.state.list = [...INSTRUMENTS, { instrument: 'Raw-3', disabled: true }]
    await watching(useAcquisition())
    await showAll()

    expect(rooms()).toEqual(new Set(['Orbi-1', 'Tof-2']))
  })

  it('holds no room for a focused instrument the user has no access to', async () => {
    instrumentStore.state.focused = { instrument: 'Raw-3', disabled: true }
    const store = useAcquisition()
    store.setWatching(true)
    await nextTick()

    expect(rooms()).toEqual(new Set())
  })

  it('takes a room for an instrument that appears later', async () => {
    await watching(useAcquisition())
    await showAll()

    instrumentStore.state.list = [...INSTRUMENTS, { instrument: 'Api-3' }]
    await nextTick()

    expect(rooms()).toContain('Api-3')
  })

  it('gives the other rooms back when an instrument is focused again', async () => {
    await watching(useAcquisition())
    await showAll()

    instrumentStore.state.focused = { instrument: 'Tof-2' }
    await nextTick()

    expect(dropped()).toEqual(new Set(['Orbi-1']))
  })

  it('gives every room back when the list leaves the screen', async () => {
    const store = await watching(useAcquisition())
    await showAll()

    store.setWatching(false)
    await nextTick()

    expect(dropped()).toEqual(new Set(['Orbi-1', 'Tof-2']))
  })

  it('reloads when the list comes back, having heard nothing while away', async () => {
    const store = await watching(useAcquisition())
    store.setWatching(false)
    await nextTick()
    api.http.get.mockClear()

    store.setWatching(true)
    await nextTick()

    expect(api.http.get).toHaveBeenCalled()
  })

  it('asks the server for no instrument in particular', async () => {
    const store = await watching(useAcquisition())
    await showAll()
    await store.load()

    expect(lastRequest()[1].params.instrument).toBeUndefined()
  })

  it('ignores a file created on an instrument the list is not showing', async () => {
    await watching(useAcquisition())

    handler('acquisition_created')({ record: { instrument: 'Tof-2' } })
    vi.advanceTimersByTime(5000)

    expect(api.http.get).not.toHaveBeenCalled()
  })

  // The server announces a brand new instrument's first file into that
  // instrument's room - before the instrument itself exists, so before anyone
  // could have joined it. The event is lost, and the instrument turning up in
  // the list is the only remaining sign that there is something to fetch.
  it('reloads when an instrument it has never seen appears', async () => {
    await watching(useAcquisition())
    await showAll()

    instrumentStore.state.list = [...INSTRUMENTS, { instrument: 'Api-3' }]
    await nextTick()
    vi.advanceTimersByTime(400)

    expect(api.http.get).toHaveBeenCalled()
  })

  it('leaves a new instrument alone while one is focused', async () => {
    await watching(useAcquisition())

    instrumentStore.state.list = [...INSTRUMENTS, { instrument: 'Api-3' }]
    await nextTick()
    vi.advanceTimersByTime(5000)

    expect(api.http.get).not.toHaveBeenCalled()
  })

  it('reloads once for a burst of files from several instruments', async () => {
    await watching(useAcquisition())
    await showAll()

    for (const instrument of ['Orbi-1', 'Tof-2', 'Orbi-1']) {
      handler('acquisition_created')({ record: { instrument } })
    }
    vi.advanceTimersByTime(400)

    expect(api.http.get).toHaveBeenCalledTimes(1)
  })

  // Several instruments ingesting at once never go quiet for the debounce's
  // wait, and a plain debounce would then hold the reload off for as long as
  // the traffic lasted - leaving the list stale exactly while it is busiest.
  it('still reloads under a stream of events that never pauses', async () => {
    await watching(useAcquisition())
    await showAll()

    for (let elapsed = 0; elapsed < 3000; elapsed += 200) {
      handler('acquisition_created')({ record: { instrument: 'Orbi-1' } })
      vi.advanceTimersByTime(200)
    }

    expect(api.http.get).toHaveBeenCalled()
  })
})

// The filename search is the server's, as the status filter is: it spans
// every page, the paginator counts its matches, and a search that shrinks the
// list starts it from the first page, so no page past its end is asked for.
// The request waits for typing to pause.
describe('acquisition store: the filename search', () => {
  const SEARCH_WAIT_MS = 300

  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const typed = async (store, text) => {
    store.search = text
    await nextTick()
  }

  it('asks the server once typing pauses, from the first page', async () => {
    const store = useAcquisition()
    store.first = 200
    store.selected = [row('sf-1', 'done')]
    api.http.get.mockClear()

    await typed(store, 'spr')
    await typed(store, 'spring')
    vi.advanceTimersByTime(SEARCH_WAIT_MS - 1)
    await nextTick()
    expect(api.http.get).not.toHaveBeenCalled()

    vi.advanceTimersByTime(1)
    await nextTick()

    expect(api.http.get).toHaveBeenCalledTimes(1)
    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files/recent')
    expect(config.params.filename_contains).toBe('spring')
    expect(config.params.page).toBe(0)
    expect(store.first).toBe(0)
    expect(store.selected).toEqual([])
  })

  it('counts the matches the server counted', async () => {
    const store = useAcquisition()
    api.http.get.mockResolvedValue({ data: { data: [row('sf-1', 'done')], results: 342 } })

    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await vi.runAllTimersAsync()

    expect(store.total).toBe(342)
  })

  it('searches a date range and all time too', async () => {
    const store = useAcquisition()
    store.time.range.min = new Date('2026-09-01T00:00:00Z')
    await nextTick()

    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()

    const [url, config] = lastRequest()
    expect(url).toBe('/sample/files')
    expect(config.params.filename_contains).toBe('blank')
  })

  it('keeps the search on a page change, a sort and a background refresh', async () => {
    const store = useAcquisition()
    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()

    store.setPage({ first: 100, rows: 100 })
    expect(lastRequest()[1].params).toMatchObject({ filename_contains: 'blank', page: 1 })

    store.setSort({ sortField: 'filename', sortOrder: 1 })
    expect(lastRequest()[1].params.filename_contains).toBe('blank')

    api.http.get.mockClear()
    handler('acquisition_created')({ record: { instrument: 'Orbi-1', filename: 'BLANK_7.raw' } })
    vi.advanceTimersByTime(RELOAD_WAIT_AND_SOME_MS)
    expect(api.http.get).toHaveBeenCalledTimes(1)
    expect(lastRequest()[1].params.filename_contains).toBe('blank')
  })

  it('leaves the list alone for a new file the search does not find', async () => {
    const store = useAcquisition()
    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()
    api.http.get.mockClear()

    handler('acquisition_created')({ record: { instrument: 'Orbi-1', filename: 'run_7.raw' } })
    vi.advanceTimersByTime(RELOAD_WAIT_AND_SOME_MS)

    expect(api.http.get).not.toHaveBeenCalled()
  })

  it('reloads for a status update only when the search finds the file', async () => {
    const store = useAcquisition()
    store.processingStatus = ['failed']
    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()
    api.http.get.mockClear()

    const failed = (id, filename) => ({ ...row(id, 'failed'), filename })
    handler('acquisition_updated')({ record_id: 'sf-8', record: failed('sf-8', 'run_8.raw') })
    vi.advanceTimersByTime(RELOAD_WAIT_AND_SOME_MS)
    expect(api.http.get).not.toHaveBeenCalled()

    handler('acquisition_updated')({ record_id: 'sf-9', record: failed('sf-9', 'Blank_9.raw') })
    vi.advanceTimersByTime(RELOAD_WAIT_AND_SOME_MS)
    expect(api.http.get).toHaveBeenCalledTimes(1)
  })

  it('sends no search for an empty or blank box, and asks at once when it is emptied', async () => {
    const store = useAcquisition()
    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()
    api.http.get.mockClear()

    await typed(store, '   ')
    await nextTick()

    expect(api.http.get).toHaveBeenCalledTimes(1)
    expect(lastRequest()[1].params.filename_contains).toBeUndefined()
  })

  it('sends the text without the spaces around it', async () => {
    const store = useAcquisition()
    await typed(store, '  blank run ')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()

    expect(lastRequest()[1].params.filename_contains).toBe('blank run')
  })

  // Clear filters changes the search, the time and the status in one go: one
  // request, and no search typed just before it arriving after it.
  it('is cleared with the other filters in one request, the wait included', async () => {
    const store = useAcquisition()
    store.processingStatus = ['failed']
    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()
    await typed(store, 'blanks')
    api.http.get.mockClear()

    store.resetFilters()
    await nextTick()
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()

    expect(api.http.get).toHaveBeenCalledTimes(1)
    expect(store.searchQuery).toBe('')
    expect(lastRequest()[1].params.filename_contains).toBeUndefined()
  })

  it('is cleared when a notification opens its files, the wait included', async () => {
    const store = useAcquisition()
    await typed(store, 'blank')
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()
    await typed(store, 'blanks')
    api.http.get.mockClear()

    store.showFiles({ instrument: 'Orbi-1', status: 'failed', since: null })
    await nextTick()
    vi.advanceTimersByTime(SEARCH_WAIT_MS)
    await nextTick()

    expect(store.search).toBe('')
    expect(api.http.get).toHaveBeenCalledTimes(1)
    expect(lastRequest()[1].params.filename_contains).toBeUndefined()
  })
})
