import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'

// The batch charts label their intensities with the units the backend serves on
// each sample row (`intensity_units`): each point's hover its own sample's, and
// the axis the unit every sample shares, or none for a batch of Orbitrap and TOF
// samples. The Sum mode reads the sample's `intensity_sum`, which an Orbitrap is
// served none of: the charts offer the mode only where every sample has one.

const ORBI = {
  intensity: 'counts',
  intensity_sum: null
}
const TOF = {
  intensity: 'ions/s·ns',
  intensity_sum: 'ions·ns'
}

const { app } = vi.hoisted(() => ({ app: {} }))

vi.mock('@/stores', async () => {
  const { reactive } = await import('vue')
  Object.assign(
    app,
    reactive({
      ui: {
        darkmode: { active: false },
        tab: { active: 'batch' },
        scope: { active: null },
        help: { docUrl: (path = '') => `/docs/${path}` }
      },
      data: {
        batch: { focused: { sample_batch_name: 'Batch' } },
        sample: { list: [], selected: [], selectedIds: [] },
        match: {
          collection: { focused: null },
          ion: { selected: [] },
          visualized: { clear: () => {} }
        }
      }
    })
  )
  return { useApp: () => app }
})

vi.mock('@/lib/toolbars', () => ({
  ToolbarIntensityScale: {
    name: 'ToolbarIntensityScale',
    props: ['modelValue', 'sumOffered'],
    emits: ['update:modelValue'],
    template: '<span />'
  },
  ToolbarDrawMode: { props: ['modelValue'], template: '<span />' }
}))
vi.mock('@/lib/charts/selection', async () => {
  const { ref } = await import('vue')
  return { useSelectedSamplePoints: () => ref([]) }
})
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useSampleScroller: () => ({ scrollToSample: () => {}, scrollToSamples: () => {} }),
  focusSamplePeak: () => {}
}))

const chartData = vi.hoisted(() => ({
  traces: [],
  xField: null,
  xFields: [],
  pending: false,
  resetChart: 0,
  error: null,
  truncated: false,
  selectedCount: 0,
  plottedCount: 0
}))
vi.mock('@/lib/charts/ChartBatchOverview/data', () => ({ useChartData: () => chartData }))
vi.mock('@/lib/charts/ChartBatchAssignments/data', () => ({
  useChartAssignmentsData: () => chartData
}))
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    name: 'BaseChartPlotly',
    props: ['id', 'title', 'data', 'layout', 'config', 'loading'],
    methods: { resize: () => {}, resetZoom: () => {} },
    template: '<div><slot name="settings" /></div>'
  }
}))

const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { default: ChartBatchOverview } =
  await import('@/lib/charts/ChartBatchOverview/ChartBatchOverview.vue')
const { default: ChartBatchAssignments } =
  await import('@/lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue')

const sample = (id, units, length = 10) => ({
  sample_item_id: id,
  datetime: `2026-01-01T1${id}:00:00`,
  length,
  intensity_units: units
})

function mountChart(component) {
  return mount(component, {
    global: {
      directives: { help: {}, tooltip: {} },
      stubs: { Select: true, FloatLabel: true, ProgressSpinner: true }
    }
  })
}

async function toSum(wrapper) {
  wrapper
    .findComponent({ name: 'ToolbarIntensityScale' })
    .vm.$emit('update:modelValue', { mode: 'sum', max: null, log: true })
  await nextTick()
}

const toolbar = (wrapper) => wrapper.findComponent({ name: 'ToolbarIntensityScale' })
const plot = (wrapper) => wrapper.findComponent(BaseChartPlotly)

beforeEach(() => {
  setActivePinia(createPinia())
})

describe.each([
  ['ChartBatchOverview', ChartBatchOverview],
  ['ChartBatchAssignments', ChartBatchAssignments]
])('%s intensity units', (_, component) => {
  beforeEach(() => {
    chartData.traces = [{ name: 'a', y: [1, 2], marker: { color: 'red' } }]
  })

  it("names the samples' shared unit on the axis and on each point", () => {
    app.data.sample.list = [sample(1, ORBI), sample(2, ORBI)]
    const wrapper = mountChart(component)

    expect(plot(wrapper).props('layout').yaxis.title.text).toBe('Intensity [counts]')
    expect(
      plot(wrapper)
        .props('data')[0]
        .customdata.map(([, unit]) => unit)
    ).toEqual(['counts', 'counts'])
  })

  it('reads the Sum mode unit, and scales by each sample length', async () => {
    app.data.sample.list = [sample(1, TOF, 10), sample(2, TOF, 20)]
    const wrapper = mountChart(component)
    await toSum(wrapper)

    expect(plot(wrapper).props('layout').yaxis.title.text).toBe('Intensity [ions·ns]')
    expect(
      plot(wrapper)
        .props('data')[0]
        .customdata.map(([, unit]) => unit)
    ).toEqual(['ions·ns', 'ions·ns'])
    expect(plot(wrapper).props('data')[0].y).toEqual([10, 40])
  })

  it('names no unit on the axis of a batch of both instruments, each point its own', () => {
    app.data.sample.list = [sample(1, ORBI), sample(2, TOF)]
    const wrapper = mountChart(component)

    expect(plot(wrapper).props('layout').yaxis.title.text).toBe('Intensity')
    expect(
      plot(wrapper)
        .props('data')[0]
        .customdata.map(([, unit]) => unit)
    ).toEqual(['counts', 'ions/s·ns'])
  })

  it('shows no unit for a sample the backend names none for', () => {
    app.data.sample.list = [sample(1, undefined), sample(2, { intensity: null })]
    const wrapper = mountChart(component)

    expect(plot(wrapper).props('layout').yaxis.title.text).toBe('Intensity')
    expect(
      plot(wrapper)
        .props('data')[0]
        .customdata.map(([, unit]) => unit)
    ).toEqual(['', ''])
  })

  it.each([
    ['a TOF batch', [TOF, TOF], true],
    ['an Orbitrap batch', [ORBI, ORBI], false],
    ['a batch of both', [ORBI, TOF], false],
    ['a TOF batch with a sample of no known unit', [TOF, undefined], false]
  ])('offers Sum by the samples drawn: %s', (_, units, offered) => {
    app.data.sample.list = units.map((unit, i) => sample(i, unit))

    expect(toolbar(mountChart(component)).props('sumOffered')).toBe(offered)
  })

  it('goes back to the average when a sample that has no Sum joins', async () => {
    app.data.sample.list = [sample(1, TOF, 10), sample(2, TOF, 20)]
    const wrapper = mountChart(component)
    await toSum(wrapper)
    expect(plot(wrapper).props('data')[0].y).toEqual([10, 40])

    app.data.sample.list = [sample(1, TOF, 10), sample(2, ORBI, 20)]
    await nextTick()

    expect(toolbar(wrapper).props('modelValue').mode).toBe('average')
    expect(plot(wrapper).props('data')[0].y).toEqual([1, 2])
  })
})
