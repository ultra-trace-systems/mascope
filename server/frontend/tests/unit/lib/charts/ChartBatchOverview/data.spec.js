import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick, reactive, toRaw } from 'vue'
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
import { TIC_LEGEND_RANK, ink } from '@/lib/charts/colors.js'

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

  it('lists the TIC first in the legend but keeps it the last trace (MAS-1720)', async () => {
    // Plotly lists traces in array order at its default rank of 1000, so with
    // many ions the TIC's entry fell below the legend's fold. The rank moves
    // only the entry: the click handler reads traces[curveNumber] and the ion
    // colours go by index, so the array order must stay as it was.
    api.http.post.mockResolvedValue(
      ['ion-1', 'ion-2', 'ion-3'].map((id) =>
        seriesRecord(id, {
          sample_item_ids: ['s1'],
          sample_peak_intensity_sums: [5],
          match_categories: [1]
        })
      )
    )

    mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2', 'ion-3']
    await flushAsync()

    expect(store.traces.map((t) => t.matchData?.target_ion_id ?? t.name)).toEqual([
      'ion-1',
      'ion-2',
      'ion-3',
      'TIC'
    ])
    const tic = store.traces.at(-1)
    expect(tic.legendrank).toBe(TIC_LEGEND_RANK)
    expect(TIC_LEGEND_RANK).toBeLessThan(1000)
    for (const ion of store.traces.slice(0, -1)) expect(ion.legendrank).toBeUndefined()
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

  // The symbol is the chart's key to the match category, which the Batch help
  // card states: filled for a probable match in some sample, open otherwise.
  it('draws an ion open when no sample holds a probable match of it', async () => {
    api.http.post.mockResolvedValue([
      seriesRecord('ion-1', {
        sample_item_ids: ['s1', 's2'],
        sample_peak_intensity_sums: [5, 6],
        match_categories: [1, 0]
      })
    ])

    mockApp.data.match.ion.selectedIds = ['ion-1']
    await flushAsync()

    expect(store.traces[0].marker.symbol).toBe('square-open')
  })

  it("labels each point with its own sample's intensity unit, as the backend serves it", async () => {
    const [s1, s2] = mockApp.data.sample.list
    s1.intensity_units = { intensity: 'counts' }
    s2.intensity_units = { intensity: 'ions/s·ns' }
    try {
      api.http.post.mockResolvedValue([
        seriesRecord('ion-1', {
          sample_item_ids: ['s1'],
          sample_peak_intensity_sums: [5],
          match_categories: [1]
        })
      ])
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await flushAsync()

      expect(store.traces[0].customdata.map(([, unit]) => unit)).toEqual([
        'counts',
        'ions/s·ns',
        ''
      ])
    } finally {
      delete s1.intensity_units
      delete s2.intensity_units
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

  describe('x-axis pick', () => {
    const originalSamples = mockApp.data.sample.list

    /** The three samples, each with the given extra fields and annotations. */
    const reload = (extra = {}, attributes = null) => {
      mockApp.data.sample.list = originalSamples.map((sample) => ({
        ...sample,
        ...extra,
        ...(attributes ? { sample_item_attributes: { ...attributes } } : {})
      }))
    }

    const pick = (field, kind) => {
      store.xField = store.xFields.find((entry) => entry.field === field && entry.kind === kind)
      expect(store.xField).toBeDefined()
    }

    afterEach(() => {
      mockApp.data.sample.list = originalSamples
    })

    it('starts on Datetime', () => {
      expect(store.xField).toMatchObject({ field: 'datetime', kind: 'standard' })
    })

    it('plots a picked annotation, with no x for a sample that lacks it', async () => {
      api.http.post.mockResolvedValue([
        seriesRecord('ion-1', {
          sample_item_ids: ['s1'],
          sample_peak_intensity_sums: [5],
          match_categories: [1]
        })
      ])
      const [s1, s2, s3] = originalSamples
      mockApp.data.sample.list = [
        { ...s1, sample_item_attributes: { operator: 'a' } },
        { ...s2, sample_item_attributes: null },
        { ...s3, sample_item_attributes: { operator: 'b' } }
      ]
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await flushAsync()
      pick('operator', 'custom')

      expect(store.traces).toHaveLength(2) // ion-1 + TIC
      for (const trace of store.traces) expect(trace.x).toEqual(['a', undefined, 'b'])
    })

    it('tells an annotation from a sample field of the same name', async () => {
      reload({}, { length: 'short' })
      await nextTick()

      pick('length', 'custom')
      expect(store.traces.at(-1).x).toEqual(['short', 'short', 'short'])

      pick('length', 'standard')
      expect(store.traces.at(-1).x).toEqual([2, 2, 2])
    })

    it('plots the time of day on a dummy date', () => {
      pick('time_of_day', 'custom')
      expect(store.traces.at(-1).x).toEqual([
        '1970-01-01T10:00:00',
        '1970-01-01T11:00:00',
        '1970-01-01T12:00:00'
      ])
    })

    it('keeps a picked annotation when the sample list reloads with it', async () => {
      reload({}, { operator: 'a' })
      await nextTick()
      pick('operator', 'custom')

      reload({}, { operator: 'b' })
      await nextTick()

      expect(store.xField).toMatchObject({ field: 'operator', kind: 'custom' })
      // re-pointed at the recomputed entry, not left on the stale object
      expect(store.xFields.map(toRaw)).toContain(toRaw(store.xField))
    })

    it('re-reads the type of a kept standard field', async () => {
      pick('length', 'standard')
      expect(store.xField.type).toBe('number')

      reload({ length: '2 min' })
      await nextTick()

      expect(store.xField).toMatchObject({ field: 'length', kind: 'standard', type: 'string' })
    })

    it('falls back to Datetime when the picked field is gone from every sample', async () => {
      reload({}, { operator: 'a' })
      await nextTick()
      pick('operator', 'custom')

      reload()
      await nextTick()

      expect(store.xField).toMatchObject({ field: 'datetime', kind: 'standard' })
    })

    it('does not keep a pick whose field name returns under another kind', async () => {
      reload({ operator: 'x' })
      await nextTick()
      pick('operator', 'standard')

      reload({}, { operator: 'a' })
      await nextTick()

      expect(store.xField).toMatchObject({ field: 'datetime', kind: 'standard' })
    })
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

    // Correcting a value reloads the sample list, and the registry's answer may
    // come after the samples: the picked field stays, with the axis it has now.
    it('keeps the picked field, with its new axis, when samples and registry reload', async () => {
      mockApp.data.metadataField = { list: [] }
      store.$dispose()
      store = useChartData()
      store.xField = shared().find(({ key }) => key === 'depth')
      expect(store.xField.axis).toBe('category')

      mockApp.data.metadataField = { list: FIELDS }
      await nextTick()
      expect(store.xField).toMatchObject({ key: 'depth', kind: 'metadata', axis: 'linear' })

      mockApp.data.sample.list[0].acquisition_metadata = { depth: 3 }
      await nextTick()
      expect(store.xField).toMatchObject({ key: 'depth', axis: 'linear' })
      expect(store.traces.at(-1).x).toEqual([3, 12.5, null])
    })
  })
})
