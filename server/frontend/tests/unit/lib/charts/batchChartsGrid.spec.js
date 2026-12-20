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
        scope: { active: null },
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
    props: ['id', 'title', 'subtitle', 'data', 'layout', 'config', 'selectedPoints', 'loading'],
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

// The Batch chart's title says only what the top bar's breadcrumb does not
// (MAS-155): how many samples it spans, and under it how many selected ions it
// draws. The batch and the collection are the breadcrumb's; the unit is on the
// y axis. The title keeps its two lines in every state with a batch open: a
// title that went down to one line as a collection opened sent the figure
// into a redraw that froze the page.
describe('ChartBatchOverview title', () => {
  afterEach(() => {
    app.data.batch.focused = { sample_batch_name: 'Batch' }
    app.data.sample.list = []
    app.data.match.collection.focused = null
    app.data.match.ion.selected = []
  })

  const titled = async () => {
    const wrapper = mount(ChartBatchOverview, {
      global: { stubs: { Select: true, FloatLabel: true } }
    })
    await nextTick()
    const plot = wrapper.findComponent(BaseChartPlotly)
    return { title: plot.props('title'), subtitle: plot.props('subtitle'), plot }
  }

  it('counts the samples, and asks for a collection, without naming the batch', async () => {
    app.data.sample.list = [{ length: 1 }, { length: 1 }]

    const { title, subtitle } = await titled()

    expect(title).toBe('2 samples')
    expect(subtitle).toBe('Select a target collection to visualize matches')
    expect(title).not.toContain('Batch')
  })

  it('counts the selected ions, without naming the collection', async () => {
    app.data.sample.list = [{ length: 1 }]
    app.data.match.collection.focused = { target_collection_name: 'Calibrants' }
    app.data.match.ion.selected = [{}, {}, {}]

    const { title, subtitle } = await titled()

    expect(title).toBe('1 sample')
    expect(subtitle).toBe('<i>3 selected ions</i>')
    expect(title + subtitle).not.toContain('Calibrants')
  })

  it('names one selected ion in the singular', async () => {
    app.data.match.collection.focused = { target_collection_name: 'Calibrants' }
    app.data.match.ion.selected = [{}]

    const { title, subtitle } = await titled()
    expect(title).toBe('0 samples')
    expect(subtitle).toBe('<i>1 selected ion</i>')
  })

  it('has no title or hint with no batch open', async () => {
    app.data.batch.focused = null

    const { title, subtitle } = await titled()

    expect(title).toBe('')
    expect(subtitle).toBeNull()
  })

  // The export's file name keeps what the title leaves to the breadcrumb, so
  // charts saved from several batches can be told apart. BaseChartPlotly
  // merges `config` shallowly: the export's other options go along with it.
  it('names the batch in the PNG export', async () => {
    app.data.batch.focused = { sample_batch_name: 'Spring run-2' }
    app.data.sample.list = [{ length: 1 }]

    const { plot } = await titled()

    expect(plot.props('config').toImageButtonOptions).toEqual({
      format: 'png',
      filename: 'spring_run_2',
      height: 500,
      width: 700,
      scale: 1
    })
  })

  it('names the batch and the collection in the PNG export', async () => {
    app.data.batch.focused = { sample_batch_name: 'Spring: A/B' }
    app.data.match.collection.focused = { target_collection_name: 'Calibrants' }

    const { plot } = await titled()

    expect(plot.props('config').toImageButtonOptions.filename).toBe('spring_ab_calibrants')
  })

  it("keeps the samples' unit on the y axis", async () => {
    app.data.sample.list = [{ length: 1, intensity_units: { intensity: 'counts' } }]

    const { plot } = await titled()

    expect(plot.props('layout').yaxis.title.text).toBe('Intensity [counts]')
  })
})
