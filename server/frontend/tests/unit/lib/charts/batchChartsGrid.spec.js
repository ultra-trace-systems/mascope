import { describe, it, expect, vi, afterEach } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { nextTick } from 'vue'

import { ink } from '@/lib/charts/colors.js'

// The two batch charts draw their axes' grid in the theme's grid colour, and
// redraw it when the theme changes. #333333 at 60 %, the grid both themes drew
// before MAS-159, is 1.1 to 1.2:1 on the dark grounds, which hides it.

const { app } = vi.hoisted(() => ({ app: {} }))

vi.mock('@/stores', async () => {
  const { reactive } = await import('vue')
  Object.assign(
    app,
    reactive({
      data: {
        batch: { focused: { sample_batch_name: 'Batch' } },
        sample: { list: [], selectedIds: [], unfocus: () => {} },
        match: { collection: { focused: null }, ion: { selected: [] } }
      },
      ui: {
        darkmode: { active: false },
        help: { docUrl: (path = '') => `/docs/${path}` }
      }
    })
  )
  return { useApp: () => app }
})

vi.mock('@/lib/toolbars', () => ({ ToolbarDrawMode: true, ToolbarIntensityScale: true }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useSampleScroller: () => ({ scrollToSamples: () => {} }),
  focusSamplePeak: () => {}
}))
const chartData = () => ({
  traces: [],
  xFields: [],
  xField: null,
  resetChart: false,
  pending: false,
  error: null
})
vi.mock('@/lib/charts/ChartBatchOverview/data', () => ({ useChartData: chartData }))
vi.mock('@/lib/charts/ChartBatchAssignments/data', () => ({
  useChartAssignmentsData: chartData
}))
// The figure is Plotly's; the stub keeps the layout it was handed.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'subtitle', 'data', 'layout', 'selectedPoints', 'loading'],
    methods: { resetZoom: () => {} },
    template: '<div class="plot" />'
  }
}))

const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { default: ChartBatchOverview } =
  await import('@/lib/charts/ChartBatchOverview/ChartBatchOverview.vue')
const { default: ChartBatchAssignments } =
  await import('@/lib/charts/ChartBatchAssignments/ChartBatchAssignments.vue')

enableAutoUnmount(afterEach)

afterEach(() => {
  app.ui.darkmode.active = false
})

/** The two axes' grid colours as the chart hands them to Plotly. */
const grids = (wrapper) => {
  const layout = wrapper.findComponent(BaseChartPlotly).props('layout')
  return [layout.xaxis.gridcolor, layout.yaxis.gridcolor]
}

describe.each([
  ['ChartBatchOverview', ChartBatchOverview],
  ['ChartBatchAssignments', ChartBatchAssignments]
])('%s grid', (name, Chart) => {
  it("draws the light theme's grid in the light theme", async () => {
    const wrapper = mount(Chart, { global: { stubs: { Select: true, FloatLabel: true } } })
    await nextTick()
    expect(grids(wrapper)).toEqual([ink.light.grid, ink.light.grid])
  })

  it("draws the dark theme's grid in the dark theme, and recolours it on a switch", async () => {
    app.ui.darkmode.active = true
    const wrapper = mount(Chart, { global: { stubs: { Select: true, FloatLabel: true } } })
    await nextTick()
    expect(grids(wrapper)).toEqual([ink.dark.grid, ink.dark.grid])

    app.ui.darkmode.active = false
    await nextTick()
    expect(grids(wrapper)).toEqual([ink.light.grid, ink.light.grid])
  })
})
