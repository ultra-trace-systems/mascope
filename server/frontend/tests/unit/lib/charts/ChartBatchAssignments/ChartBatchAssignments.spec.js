import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'

// The batch chart in the detail column on Whole batch (MAS-713): its cursor, a
// dotted line at the focused sample, and a click on a point that focuses that
// sample and its peak and leaves the ledger on Whole batch, where the chart is
// drawn.

const SAMPLES = [
  { sample_item_id: 's-1', datetime: '2026-01-01T10:00:00', length: 2 },
  { sample_item_id: 's-2', datetime: '2026-01-01T11:00:00', length: 2 },
  { sample_item_id: 's-3', datetime: '2026-01-01T12:00:00', length: 2 }
]
const X = SAMPLES.map((sample) => sample.datetime)

const state = reactive({ focusedId: null, traces: [] })
const app = reactive({
  data: {
    batch: { focused: { sample_batch_name: 'Batch 1' } },
    sample: {
      list: SAMPLES,
      get focusedId() {
        return state.focusedId
      },
      selectedIds: [],
      unfocus: vi.fn()
    }
  },
  ui: {
    darkmode: { active: false },
    help: { docUrl: (path = '') => `/docs/${path}` },
    // No window brushed on the scope strip (lib/scope/useWindowRange.js).
    scope: { active: null }
  }
})
vi.mock('@/stores', () => ({ useApp: () => app }))

const data = reactive({
  get traces() {
    return state.traces
  },
  pending: false,
  error: null,
  truncated: false,
  selectedCount: 1,
  drawnSelectedCount: 1,
  openDrawnUnticked: false,
  resetChart: 0,
  xField: { field: 'datetime', label: 'Datetime' },
  xFields: [],
  samplePeakIdAt: vi.fn((curve, point) => `peak-${curve}-${point}`)
})
vi.mock('@/lib/charts/ChartBatchAssignments/data', () => ({
  useChartAssignmentsData: () => data
}))

const focusSamplePeak = vi.fn(() => Promise.resolve('peak'))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  focusSamplePeak: (...args) => focusSamplePeak(...args),
  useSampleScroller: () => ({ scrollToSamples: vi.fn() })
}))
vi.mock('@/lib/toolbars', () => ({
  ToolbarDrawMode: { name: 'ToolbarDrawMode', emits: ['update:modelValue'], template: '<div />' },
  ToolbarIntensityScale: { template: '<div />' }
}))
// Plotly's figure, reduced to what it is handed and the click it gives back.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    name: 'BaseChartPlotly',
    props: ['id', 'title', 'subtitle', 'data', 'layout', 'selectedPoints'],
    emits: ['click', 'select', 'zoom', 'dragmode'],
    methods: { resetZoom() {} },
    template: '<div class="plot"><slot name="settings" /></div>'
  }
}))

const { default: ChartBatchAssignments } =
  await import('@/lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue')
const { ink } = await import('@/lib/charts/colors.js')

const trace = (name) => ({ name, x: X, y: [1, 2, 3], marker: { color: '#123456' } })

const mountChart = () =>
  mount(ChartBatchAssignments, {
    global: { directives: { help: {} }, stubs: { Select: true, FloatLabel: true } }
  })
const plot = (wrapper) => wrapper.findComponent({ name: 'BaseChartPlotly' })

beforeEach(() => {
  vi.clearAllMocks()
  state.focusedId = null
  state.traces = [trace('C6H6O'), trace('TIC')]
})

describe('ChartBatchAssignments: the cursor', () => {
  it('draws no line while no sample is focused', () => {
    expect(plot(mountChart()).props('layout').shapes).toEqual([])
  })

  it("draws a dotted line at the focused sample, at the traces' x for it", async () => {
    state.focusedId = 's-2'
    const wrapper = mountChart()

    const [line] = plot(wrapper).props('layout').shapes
    expect(line).toMatchObject({
      type: 'line',
      xref: 'x',
      yref: 'paper',
      x0: X[1],
      x1: X[1],
      y0: 0,
      y1: 1,
      line: { color: ink.light.focusedPeak, dash: 'dot' }
    })

    // It follows the focus.
    state.focusedId = 's-3'
    await flushPromises()
    expect(plot(wrapper).props('layout').shapes[0].x0).toBe(X[2])
  })

  it('draws none for a focused sample the list does not hold, or with no traces', async () => {
    state.focusedId = 's-9'
    const wrapper = mountChart()
    expect(plot(wrapper).props('layout').shapes).toEqual([])

    state.focusedId = 's-1'
    state.traces = []
    await flushPromises()
    expect(plot(wrapper).props('layout').shapes).toEqual([])
  })
})

describe('ChartBatchAssignments: a click on a point', () => {
  it('focuses its sample and peak, and leaves the ledger on Whole batch', async () => {
    const wrapper = mountChart()
    plot(wrapper).vm.$emit('click', { pointIndex: 1, curveNumber: 0 })
    await flushPromises()

    expect(focusSamplePeak).toHaveBeenCalledTimes(1)
    expect(focusSamplePeak).toHaveBeenCalledWith(app, SAMPLES[1], 'peak-0-1', { show: false })
  })

  it('unfocuses the sample on a point no sample stands for', async () => {
    const wrapper = mountChart()
    plot(wrapper).vm.$emit('click', { pointIndex: 7, curveNumber: 0 })
    await flushPromises()

    expect(focusSamplePeak).not.toHaveBeenCalled()
    expect(app.data.sample.unfocus).toHaveBeenCalledTimes(1)
  })
})

describe('ChartBatchAssignments: the open batch peak (MAS-2016)', () => {
  it.each([
    [{ ticked: 0, open: true }, 'the open batch peak'],
    [{ ticked: 1, open: false }, '1 selected batch peak'],
    [{ ticked: 2, open: true }, '2 selected batch peaks and the open one'],
    [{ ticked: 300, open: true, of: 350 }, '300 of 350 selected batch peaks and the open one'],
    [{ ticked: 0, open: false, pending: true }, 'loading']
  ])('says what it draws: %o', ({ ticked, open, of, pending = false }, text) => {
    Object.assign(data, {
      drawnSelectedCount: ticked,
      openDrawnUnticked: open,
      truncated: of != null,
      selectedCount: of ?? ticked,
      pending
    })
    const subtitle = plot(mountChart()).props('subtitle')
    Object.assign(data, {
      drawnSelectedCount: 1,
      openDrawnUnticked: false,
      truncated: false,
      selectedCount: 1,
      pending: false
    })
    expect(subtitle.split('\t').at(-1).trim()).toBe(text)
  })

  it('asks for batch peaks with none ticked and none open', () => {
    data.drawnSelectedCount = 0
    const subtitle = plot(mountChart()).props('subtitle')
    data.drawnSelectedCount = 1
    expect(subtitle).toMatch(/^Select batch peaks/)
  })

  it('draws its line heavier than the others', async () => {
    state.traces = [
      { ...trace('C6H6O'), assignmentData: { open: false } },
      { ...trace('C7H8O'), assignmentData: { open: true } },
      trace('TIC')
    ]
    const wrapper = mountChart()
    wrapper.findComponent({ name: 'ToolbarDrawMode' }).vm.$emit('update:modelValue', 'lines')
    await flushPromises()
    const widths = plot(wrapper)
      .props('data')
      .map(({ line }) => line.width)
    expect(widths).toEqual([1, 3, 1])
  })
})
