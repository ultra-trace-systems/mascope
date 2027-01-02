import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'

// The overview chart's x axis takes its type from the chosen field: a shared
// acquisition metadata field names it (linear for a number, date for a
// datetime, categories for the rest), and Plotly guesses the others.

const mocks = vi.hoisted(() => ({ app: null, data: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/toolbars', () => ({ ToolbarDrawMode: true, ToolbarIntensityScale: true }))
vi.mock('@/lib/charts/selection', () => ({ useSelectedSamplePoints: () => [] }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useSampleScroller: () => ({ scrollToSample: vi.fn(), scrollToSamples: vi.fn() })
}))
vi.mock('@/lib/charts/ChartBatchOverview/data', () => ({ useChartData: () => mocks.data }))

import ChartBatchOverview from '@/lib/charts/ChartBatchOverview/ChartBatchOverview.vue'

const PlotStub = { name: 'PlotStub', props: ['layout'], template: '<div />' }

beforeEach(() => {
  mocks.app = reactive({
    ui: { darkmode: { active: false }, scope: { active: null } },
    data: {
      batch: { focused: { sample_batch_name: 'B' } },
      sample: { list: [] },
      match: { collection: { focused: null }, ion: { selected: [] } }
    }
  })
  mocks.data = reactive({ traces: [], xFields: [], xField: null, pending: false, resetChart: 0 })
})

function xaxis() {
  const wrapper = mount(ChartBatchOverview, {
    global: {
      stubs: {
        BaseChartPlotly: PlotStub,
        ProgressSpinner: true,
        FloatLabel: true,
        Select: true
      }
    }
  })
  return () => wrapper.findComponent(PlotStub).props('layout').xaxis
}

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('the x axis', () => {
  it('takes the axis a shared field names', async () => {
    const axis = xaxis()
    mocks.data.xField = { field: 'acquisition_metadata.depth', kind: 'metadata', axis: 'linear' }
    await nextTick()
    expect(axis().type).toBe('linear')
    mocks.data.xField = { field: 'acquisition_metadata.sampled', kind: 'metadata', axis: 'date' }
    await nextTick()
    expect(axis().type).toBe('date')
  })

  it('leaves the type to Plotly for the sample fields', async () => {
    mocks.data.xField = { field: 'datetime', kind: 'standard', type: 'string' }
    expect(xaxis()().type).toBe('-')
  })
})
