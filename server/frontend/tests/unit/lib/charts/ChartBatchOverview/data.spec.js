import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The store talks to the API and the app store at setup; both are stubbed.
vi.mock('@/api', () => ({
  api: {
    socket: { on: vi.fn(), off: vi.fn(), id: 'test-sid' },
    http: { get: vi.fn(), post: vi.fn() }
  }
}))

const mockApp = reactive({
  ui: {
    chart: { register: vi.fn() },
    darkmode: { active: false }
  },
  data: {
    batch: { focusedId: 'batch-1' },
    sample: {
      list: [
        {
          sample_item_id: 's1',
          sample_item_name: 'Sample 1',
          datetime: '2026-01-01T10:00:00',
          tic: 1000,
          length: 2
        },
        {
          sample_item_id: 's2',
          sample_item_name: 'Sample 2',
          datetime: '2026-01-01T11:00:00',
          tic: 2000,
          length: 2
        },
        {
          sample_item_id: 's3',
          sample_item_name: 'Sample 3',
          datetime: '2026-01-01T12:00:00',
          tic: 3000,
          length: 2
        }
      ]
    },
    match: {
      ion: {
        selectedIds: [],
        list: [{ target_ion_id: 'ion-1' }, { target_ion_id: 'ion-2' }]
      }
    },
    ionization: { mechanism: { filteredIds: ['mech-1'] } }
  }
})

vi.mock('@/stores', () => ({
  useApp: () => mockApp
}))

import { api } from '@/api'
import { useChartData } from '@/lib/charts/ChartBatchOverview/data'
import { ink } from '@/lib/charts/colors.js'

/** Series record as returned by POST /match/records/ion/series */
const seriesRecord = (ionId, series, extra = {}) => ({
  target_compound_id: `compound-${ionId}`,
  target_compound_name: `Compound ${ionId}`,
  target_compound_formula: 'CH4',
  target_ion_id: ionId,
  target_ion_formula: 'CH5+',
  ionization_mechanism_id: 'mech-1',
  ionization_mechanism: 'H3O+',
  match_series: series,
  ...extra
})

const flushAsync = async () => {
  // let the selection watcher run, awaited fetches resolve, and computeds settle
  await nextTick()
  await vi.waitFor(() => expect(useChartData().pending).toBe(false))
  await nextTick()
}

describe('chart.batch.overview data store', () => {
  let store

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    mockApp.data.match.ion.selectedIds = []
    mockApp.data.batch.focusedId = 'batch-1'
    store = useChartData()
  })

  afterEach(() => {
    // stop this instance's watchers so they don't react to the shared
    // mockApp in later tests
    store.$dispose()
  })

  it('requests series scoped by batch id, not per-sample id lists', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1'],
        sample_peak_intensity_sums: [5],
        match_categories: [1]
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1']
    await flushAsync()

    expect(api.http.post).toHaveBeenCalledTimes(1)
    const [url, body] = api.http.post.mock.calls[0]
    expect(url).toBe('/match/records/ion/series')
    expect(body).toEqual({ sample_batch_id: 'batch-1', target_ion_ids: ['ion-1'] })
  })

  it('loads ions in chunks of 100 per request', async () => {
    api.http.post.mockResolvedValue([])

    mockApp.data.match.ion.selectedIds = Array.from({ length: 250 }, (_, i) => `ion-${i}`)
    await flushAsync()

    expect(api.http.post).toHaveBeenCalledTimes(3)
    expect(api.http.post.mock.calls[0][1].target_ion_ids).toHaveLength(100)
    expect(api.http.post.mock.calls[2][1].target_ion_ids).toHaveLength(50)
  })

  it('builds one trace per matched ion plus TIC, with y aligned to samples', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1', 's3'],
        sample_peak_intensity_sums: [5, 7],
        match_categories: [1, 2]
      }),
      // no matches: must not produce a trace
      seriesRecord('ion-2', {
        sample_item_ids: [],
        sample_peak_intensity_sums: [],
        match_categories: []
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2']
    await flushAsync()

    expect(store.traces).toHaveLength(2) // ion-1 + TIC
    const [ionTrace, ticTrace] = store.traces
    expect(ionTrace.y).toEqual([5, null, 7]) // s2 unmatched -> null
    expect(ionTrace.matchData.target_ion_id).toBe('ion-1')
    expect(ionTrace.marker.symbol).toBe('square') // max category 2
    expect(ticTrace.name).toBe('TIC')
    expect(ticTrace.y).toEqual([1000, 2000, 3000])
  })

  it("draws the TIC in its theme's colour, and recolours it when the theme changes", async () => {
    // The TIC's open diamonds read on the ground they are drawn on: the light
    // theme's near-black would vanish on the dark one (MAS-159).
    api.http.post.mockResolvedValue([])
    mockApp.ui.darkmode.active = true
    try {
      await flushAsync()
      expect(store.traces.at(-1).name).toBe('TIC')
      expect(store.traces.at(-1).marker.color).toBe(ink.dark.tic)

      mockApp.ui.darkmode.active = false
      await nextTick()
      expect(store.traces.at(-1).marker.color).toBe(ink.light.tic)
    } finally {
      mockApp.ui.darkmode.active = false
    }
  })

  it('shares the per-sample customdata and text arrays across ion traces', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1'],
        sample_peak_intensity_sums: [5],
        match_categories: [1]
      }),
      seriesRecord('ion-2', {
        sample_item_ids: ['s2'],
        sample_peak_intensity_sums: [6],
        match_categories: [1]
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2']
    await flushAsync()

    const [a, b] = store.traces
    expect(a.customdata).toBe(b.customdata)
    expect(a.text).toBe(b.text)
    expect(a.y).not.toBe(b.y)
  })

  it('drops traces for ions filtered out by ionization mechanism', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord(
        'ion-1',
        {
          sample_item_ids: ['s1'],
          sample_peak_intensity_sums: [5],
          match_categories: [1]
        },
        { ionization_mechanism_id: 'mech-other' }
      )
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1']
    await flushAsync()

    expect(store.traces).toHaveLength(1) // TIC only
    expect(store.traces[0].name).toBe('TIC')
  })

  it('refetches series for the new batch when the ion selection persists across a batch switch', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1'],
        sample_peak_intensity_sums: [5],
        match_categories: [1]
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1']
    await flushAsync()
    expect(store.traces).toHaveLength(2) // ion-1 + TIC
    api.http.post.mockClear()

    // Switching to a batch that shares the target collection keeps the same
    // selected ion ids, so the selection watcher alone would never refetch.
    mockApp.data.batch.focusedId = 'batch-2'
    await flushAsync()

    expect(api.http.post).toHaveBeenCalledTimes(1)
    expect(api.http.post.mock.calls[0][1]).toEqual({
      sample_batch_id: 'batch-2',
      target_ion_ids: ['ion-1']
    })
    expect(store.traces).toHaveLength(2) // series reloaded for the new batch
  })

  it('clears records on batch switch when no ions are selected', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1'],
        sample_peak_intensity_sums: [5],
        match_categories: [1]
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1']
    await flushAsync()
    expect(store.traces).toHaveLength(2)
    api.http.post.mockClear()

    mockApp.data.match.ion.selectedIds = []
    await flushAsync()
    mockApp.data.batch.focusedId = 'batch-3'
    await flushAsync()

    expect(api.http.post).not.toHaveBeenCalled()
    expect(store.traces).toHaveLength(1) // TIC only
  })

  it('removes a deleted sample from every series and drops emptied ions', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1', 's2'],
        sample_peak_intensity_sums: [5, 6],
        match_categories: [1, 1]
      }),
      seriesRecord('ion-2', {
        sample_item_ids: ['s2'],
        sample_peak_intensity_sums: [9],
        match_categories: [1]
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2']
    await flushAsync()
    expect(store.traces).toHaveLength(3) // ion-1, ion-2, TIC

    // simulate the sample_match_deleted socket event
    const deletedHandler = api.socket.on.mock.calls.find(
      ([event]) => event === 'sample_match_deleted'
    )[1]
    deletedHandler({ record_id: 's2' })
    await nextTick()

    expect(store.traces).toHaveLength(2) // ion-2 emptied out; ion-1 + TIC remain
    expect(store.traces[0].y).toEqual([5, null, null])
  })

  // The shared acquisition metadata fields the samples carry are x-axis
  // choices typed by the registry: a number gets a linear axis and a datetime
  // a date axis, where a batch annotation is read as text.
  describe('shared acquisition metadata on the x axis', () => {
    const FIELDS = [
      { key: 'depth', label: 'Depth', type: 'number', unit: 'm' },
      { key: 'sampled', label: 'Sampled', type: 'datetime' },
      { key: 'env', label: 'Environment', type: 'tags', allowed_values: [] },
      { key: 'site', label: 'Site', type: 'text' }
    ]
    const VALUES = [
      { depth: 0, sampled: '2026-06-01T09:00:00+00:00', env: ['forest', 'coast'] },
      { depth: 12.5, sampled: '2026-06-02T09:00:00+00:00' },
      {}
    ]

    beforeEach(() => {
      mockApp.data.metadataField = { list: FIELDS }
      mockApp.data.sample.list.forEach((sample, i) => {
        sample.acquisition_metadata = VALUES[i]
      })
    })

    afterEach(() => {
      delete mockApp.data.metadataField
      mockApp.data.sample.list.forEach((sample) => delete sample.acquisition_metadata)
    })

    const shared = () => store.xFields.filter(({ kind }) => kind === 'metadata')

    it('offers the fields a sample carries a value of, each with its axis', () => {
      // A fresh store: the fields are read from the samples it sees.
      store.$dispose()
      store = useChartData()
      expect(shared().map(({ key, label, axis }) => [key, label, axis])).toEqual([
        ['depth', 'Depth (m)', 'linear'],
        ['sampled', 'Sampled', 'date'],
        ['env', 'Environment', 'category']
      ])
      // The object itself is no axis.
      expect(store.xFields.find(({ field }) => field === 'acquisition_metadata')).toBeUndefined()
    })

    it("plots each sample's value, a number as a number, nothing where it has none", async () => {
      store.$dispose()
      store = useChartData()
      store.xField = shared().find(({ key }) => key === 'depth')
      await nextTick()
      const tic = store.traces.at(-1)
      expect(tic.x).toEqual([0, 12.5, null])

      store.xField = shared().find(({ key }) => key === 'env')
      await nextTick()
      expect(store.traces.at(-1).x).toEqual(['forest, coast', null, null])
    })
  })
})
