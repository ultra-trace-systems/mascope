import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

// The two batch time charts take the scope's window as their x range: the
// window's ends on the acquisition clock on the Datetime axis, kept as the
// data reloads, and the user's own zoom dropped when a new window comes in.
// The chart under them is a stub that records the layout it is handed.

const h = vi.hoisted(() => ({ app: null, overview: null, assignments: null, resetZoom: null }))

vi.mock('@/stores', () => ({ useApp: () => h.app }))
vi.mock('@/lib/charts/ChartBatchOverview/data', () => ({ useChartData: () => h.overview }))
vi.mock('@/lib/charts/ChartBatchAssignments/data', () => ({
  useChartAssignmentsData: () => h.assignments
}))
vi.mock('@/lib/toolbars', () => ({ ToolbarDrawMode: true, ToolbarIntensityScale: true }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useSampleScroller: () => ({ scrollToSample: () => {}, scrollToSamples: () => {} }),
  focusSamplePeak: () => {}
}))
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    name: 'BaseChartPlotly',
    props: ['id', 'title', 'subtitle', 'data', 'selectedPoints', 'layout', 'loading'],
    emits: ['click', 'dragmode', 'select', 'zoom'],
    setup(_, { expose }) {
      expose({ resetZoom: (...args) => h.resetZoom(...args) })
      return {}
    },
    template: '<div class="plot" />'
  }
}))

import ChartBatchOverview from '@/lib/charts/ChartBatchOverview/ChartBatchOverview.vue'
import ChartBatchAssignments from '@/lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue'

const WINDOW = { t0: '2026-01-01T10:10:00Z', t1: '2026-01-01T10:40:00Z' }
// The instrument's clock is two hours ahead of UTC.
const RANGE = ['2026-01-01 12:10:00', '2026-01-01 12:40:00']
const LATER = { t0: '2026-01-01T10:20:00Z', t1: '2026-01-01T10:50:00Z' }
const LATER_RANGE = ['2026-01-01 12:20:00', '2026-01-01 12:50:00']

const SAMPLES = [
  {
    sample_item_id: 's1',
    datetime: '2026-01-01T12:00:00',
    datetime_utc: '2026-01-01T10:00:00Z',
    t0: 0,
    t1: 60,
    length: 60
  }
]

const chartData = () =>
  reactive({
    traces: [],
    xFields: [],
    xField: { field: 'datetime', label: 'Datetime' },
    resetChart: 0,
    pending: false
  })

beforeEach(() => {
  h.resetZoom = vi.fn()
  h.overview = chartData()
  h.assignments = chartData()
  h.app = reactive({
    data: {
      batch: { focused: { sample_batch_name: 'B' } },
      sample: { list: SAMPLES, selectedIds: [] },
      match: { collection: { focused: null }, ion: { selected: [] } },
      batchPeak: { selected: [] }
    },
    ui: {
      darkmode: { active: false },
      scope: { active: null },
      help: { docUrl: (path = '') => `/docs/${path}` }
    }
  })
})

beforeEach(() => {
  setActivePinia(createPinia())
})

describe.each([
  ['ChartBatchOverview', ChartBatchOverview, () => h.overview],
  ['ChartBatchAssignments', ChartBatchAssignments, () => h.assignments]
])('%s and the window', (_, Chart, data) => {
  const mountChart = () => mount(Chart, { global: { directives: { tooltip: {}, help: {} } } })
  const plot = (wrapper) => wrapper.findComponent({ name: 'BaseChartPlotly' })
  const xaxis = (wrapper) => plot(wrapper).props('layout').xaxis

  it('autoranges with no window', () => {
    const wrapper = mountChart()
    expect(xaxis(wrapper)).toMatchObject({ autorange: true, range: null })
  })

  it("takes the window's ends on the acquisition clock as its x range", async () => {
    const wrapper = mountChart()

    h.app.ui.scope.active = WINDOW
    await nextTick()

    expect(xaxis(wrapper)).toMatchObject({ range: RANGE, autorange: false })
  })

  it('keeps the window as its data reloads', async () => {
    h.app.ui.scope.active = WINDOW
    const wrapper = mountChart()

    data().traces = [{ name: 'TIC', x: [], y: [], marker: { color: 'red' } }]
    await nextTick()

    expect(xaxis(wrapper)).toMatchObject({ range: RANGE, autorange: false })
  })

  it("drops the user's zoom for a new window, and keeps it otherwise", async () => {
    h.app.ui.scope.active = WINDOW
    const wrapper = mountChart()

    plot(wrapper).vm.$emit('zoom', { rangeX: { range: ['a', 'b'] }, rangeY: null })
    // The zoom is the chart's own, read when its layout is next built.
    plot(wrapper).vm.$emit('dragmode', 'pan')
    await nextTick()
    expect(xaxis(wrapper).range).toEqual(['a', 'b'])

    h.app.ui.scope.active = LATER
    await nextTick()
    expect(xaxis(wrapper)).toMatchObject({ range: LATER_RANGE, autorange: false })
  })

  it('autoranges again when the window clears', async () => {
    h.app.ui.scope.active = WINDOW
    const wrapper = mountChart()

    h.app.ui.scope.active = null
    await nextTick()

    expect(xaxis(wrapper)).toMatchObject({ autorange: true, range: null })
  })

  it('takes no range on an axis that is no time', async () => {
    data().xField = { field: 'tic', label: 'Tic' }
    h.app.ui.scope.active = WINDOW
    const wrapper = mountChart()
    await nextTick()

    expect(xaxis(wrapper)).toMatchObject({ autorange: true, range: null })
  })

  it('resets its view to the window, or to the whole data with none', async () => {
    mountChart()
    data().resetChart += 1
    await nextTick()
    expect(h.resetZoom).toHaveBeenLastCalledWith({})

    h.app.ui.scope.active = WINDOW
    await nextTick()
    data().resetChart += 1
    await nextTick()
    expect(h.resetZoom).toHaveBeenLastCalledWith({ xRange: RANGE })
  })
})
