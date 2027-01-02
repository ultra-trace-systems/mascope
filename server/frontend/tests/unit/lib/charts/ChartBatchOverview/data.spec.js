import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick, reactive, toRaw } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'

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

/** One-sample series of an ion, at the given intensity. */
const oneSample = (ionId, sampleId = 's1', intensity = 5) =>
  seriesRecord(ionId, {
    sample_item_ids: [sampleId],
    sample_peak_intensity_sums: [intensity],
    match_categories: [1]
  })

/** Deliver a socket event to the listener the store registered for it. */
const emit = (name, event) =>
  api.socket.on.mock.calls
    .filter(([registered]) => registered === name)
    .at(-1)[1](event)

/** Make the next series request hang until the test settles it. */
const holdRequest = () => {
  const held = Promise.withResolvers()
  api.http.post.mockReturnValueOnce(held.promise)
  return held
}

const ionTraceIds = (store) =>
  store.traces.map((trace) => trace.matchData?.target_ion_id).filter(Boolean)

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

  it('keeps following rematches after the chart that created it unmounts', async () => {
    store.$dispose()
    setActivePinia(createPinia())
    api.socket.on.mockClear()
    const wrapper = mount({
      setup() {
        store = useChartData()
        return () => null
      }
    })
    api.http.post.mockResolvedValue([oneSample('ion-1')])
    mockApp.data.match.ion.selectedIds = ['ion-1']
    await flushAsync()

    wrapper.unmount()
    expect(api.socket.off).not.toHaveBeenCalled()

    api.http.post.mockResolvedValue([oneSample('ion-1', 's1', 8)])
    emit('batch_match_created', { record: { sample_batch_id: 'batch-1' } })
    await flushAsync()

    expect(store.traces[0].y).toEqual([8, null, null])
  })

  describe('a request that fails', () => {
    let listeners

    // The store lets the rejection through (the API layer has already told the
    // user), so keep Vitest from counting it as an error of the run.
    beforeEach(() => {
      listeners = process.listeners('unhandledRejection')
      process.removeAllListeners('unhandledRejection')
      process.on('unhandledRejection', () => {})
    })

    afterEach(() => {
      process.removeAllListeners('unhandledRejection')
      listeners.forEach((listener) => process.on('unhandledRejection', listener))
    })

    const failRequest = async (held) => {
      expect(store.pending).toBe(true)
      held.reject(new Error('request failed'))
      await new Promise((resolve) => setTimeout(resolve))
    }

    it('clears pending after an ion selection', async () => {
      const held = holdRequest()
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await nextTick()
      await failRequest(held)

      expect(store.pending).toBe(false)
    })

    it('clears pending after a new sample match', async () => {
      api.http.post.mockResolvedValue([])
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await flushAsync()

      const held = holdRequest()
      emit('sample_match_created', { record: { sample_item_id: 's1' } })
      await failRequest(held)

      expect(store.pending).toBe(false)
    })
  })

  describe('a response the user has moved on from', () => {
    it('leaves out an ion deselected while its series loads', async () => {
      const held = holdRequest()
      mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2']
      await nextTick()
      mockApp.data.match.ion.selectedIds = ['ion-2']
      await nextTick()
      expect(store.pending).toBe(true) // ion-2 is still loading
      held.resolve([oneSample('ion-1'), oneSample('ion-2')])
      await flushAsync()

      expect(ionTraceIds(store)).toEqual(['ion-2'])
    })

    it('leaves out an ion deselected while a new sample loads', async () => {
      api.http.post.mockResolvedValueOnce([oneSample('ion-1'), oneSample('ion-2')])
      mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2']
      await flushAsync()

      const held = holdRequest()
      emit('sample_match_created', { record: { sample_item_id: 's2' } })
      mockApp.data.match.ion.selectedIds = ['ion-2']
      await nextTick()
      held.resolve([oneSample('ion-1', 's2', 7), oneSample('ion-2', 's2', 7)])
      await flushAsync()

      expect(ionTraceIds(store)).toEqual(['ion-2'])
      expect(store.traces[0].y).toEqual([5, 7, null])
    })

    it('leaves out an ion deselected while a rematch reloads the series', async () => {
      api.http.post.mockResolvedValueOnce([oneSample('ion-1'), oneSample('ion-2')])
      mockApp.data.match.ion.selectedIds = ['ion-1', 'ion-2']
      await flushAsync()

      const held = holdRequest()
      emit('batch_match_created', { record: { sample_batch_id: 'batch-1' } })
      mockApp.data.match.ion.selectedIds = ['ion-2']
      await nextTick()
      held.resolve([oneSample('ion-1', 's1', 8), oneSample('ion-2', 's1', 8)])
      await flushAsync()

      expect(ionTraceIds(store)).toEqual(['ion-2'])
      expect(store.traces[0].y).toEqual([8, null, null])
    })

    it('drops the series of the previous batch, and asks for no more of them', async () => {
      const held = holdRequest()
      const ids = Array.from({ length: 150 }, (_, i) => `ion-${i}`)
      mockApp.data.match.ion.selectedIds = ids
      await nextTick()

      api.http.post.mockResolvedValue([])
      mockApp.data.batch.focusedId = 'batch-2'
      await flushAsync()
      // the held chunk, then the two chunks of the new batch's reload
      expect(api.http.post).toHaveBeenCalledTimes(3)

      held.resolve([oneSample('ion-1')])
      await new Promise((resolve) => setTimeout(resolve))

      expect(ionTraceIds(store)).toEqual([])
      expect(api.http.post).toHaveBeenCalledTimes(3)
    })

    it('drops a new sample of the previous batch', async () => {
      api.http.post.mockResolvedValue([])
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await flushAsync()

      const held = holdRequest()
      emit('sample_match_created', { record: { sample_item_id: 's1' } })
      mockApp.data.batch.focusedId = 'batch-2'
      await flushAsync()
      held.resolve([oneSample('ion-1')])
      await new Promise((resolve) => setTimeout(resolve))

      expect(ionTraceIds(store)).toEqual([])
    })
  })

  describe('a name with markup in it', () => {
    const originalSamples = mockApp.data.sample.list
    const typed = 'A <b>1</b> & "dry"'
    const shown = 'A &lt;b&gt;1&lt;/b&gt; &amp; "dry"'

    afterEach(() => {
      mockApp.data.sample.list = originalSamples
    })

    it('shows a compound and a mechanism as typed, in the legend and the hover', async () => {
      const names = { target_compound_name: typed, ionization_mechanism: '<i>+H</i>' }
      api.http.post.mockResolvedValue([{ ...oneSample('ion-1'), ...names }])
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await flushAsync()

      const [ion] = store.traces
      expect(ion.name).toBe(`${shown}: CH5+`)
      expect(ion.hovertemplate).toContain(`<b>${shown}: CH5+</b>`)
      expect(ion.hovertemplate).toContain('Mechanism: &lt;i&gt;+H&lt;/i&gt;')
    })

    it('shows a sample name as typed, on the ions and on the TIC', async () => {
      mockApp.data.sample.list = originalSamples.map((s) => ({ ...s, sample_item_name: typed }))
      api.http.post.mockResolvedValue([oneSample('ion-1')])
      mockApp.data.match.ion.selectedIds = ['ion-1']
      await flushAsync()

      expect(store.traces).toHaveLength(2)
      for (const trace of store.traces) expect(trace.text).toEqual([shown, shown, shown])
    })

    it('shows a text on the x axis as typed, one point per sample still', async () => {
      mockApp.data.sample.list = originalSamples.map((s, i) => ({
        ...s,
        sample_item_attributes: i === 1 ? {} : { operator: typed }
      }))
      await nextTick()
      store.xField = store.xFields.find(({ field }) => field === 'operator')

      expect(store.traces.at(-1).x).toEqual([shown, undefined, shown])
    })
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
})
