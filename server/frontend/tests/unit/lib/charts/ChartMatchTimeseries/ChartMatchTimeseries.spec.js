import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

// The time series fills its panel, and its Plotly layout names no height: a
// Plotly resize deletes a layout height and autosizes to the container, so a
// container with no height of its own collapses to nothing and the chart with
// it. The chart asks for no resize itself: BaseChartPlotly observes the
// container, which follows the splitter and takes its size when the Match tab
// shows, so neither the splitter's height nor the tab reaches the chart.

const { app, resize } = vi.hoisted(() => ({ app: {}, resize: vi.fn() }))

vi.mock('@/stores', async () => {
  const { reactive } = await import('vue')
  Object.assign(
    app,
    reactive({
      data: {
        sample: { selected: [{ length: 10 }] },
        match: { visualized: { isotopes: [{ target_isotope_id: 'm0' }] } }
      },
      ui: { split: { right: 50 }, tab: { active: 'match' }, darkmode: { active: false } }
    })
  )
  return { useApp: () => app }
})

vi.mock('@/lib/toolbars', () => ({ ToolbarIntensityScale: true }))
// The unit the visualization's traces were served in
const served = vi.hoisted(() => ({ unit: 'counts' }))
vi.mock('@/lib/charts/ChartMatchTimeseries/data.js', () => ({
  useChartData: () => ({
    traces: [{ name: 'M0', x: [0, 1], y: [1, 2] }],
    get unit() {
      return served.unit
    }
  })
}))
// The figure is Plotly's; the stub keeps the layout it was handed and counts
// any resize asked of it.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'data', 'layout'],
    methods: { resize, resetZoom: () => {} },
    template: '<div class="plot" />'
  }
}))

const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { ink } = await import('@/lib/charts/colors.js')
const { default: ChartMatchTimeseries } =
  await import('@/lib/charts/ChartMatchTimeseries/ChartMatchTimeseries.vue')

// The scale is reactive, as the app's is: the chart turns its log axis on by
// setting `log` on the scale it was handed when it mounts, and test-utils no
// longer makes a plain object prop deeply reactive.
function mountChart(attrs = {}) {
  return mount(ChartMatchTimeseries, {
    props: { modelValue: reactive({ mode: 'average', max: null, log: false }) },
    attrs
  })
}

/** The element the chart fills, the plot stub's parent, and the figure around it. */
const container = (wrapper) => wrapper.find('.plot').element.parentElement
const figure = (wrapper) => container(wrapper).parentElement

enableAutoUnmount(afterEach)

beforeEach(() => {
  resize.mockClear()
  app.ui.tab.active = 'match'
})

describe('ChartMatchTimeseries height', () => {
  it('fills its parent and names no height in the layout', async () => {
    const wrapper = mountChart()
    await nextTick()

    expect(figure(wrapper).tagName).toBe('FIGURE')
    expect(figure(wrapper).style.height).toBe('100%')
    expect(container(wrapper).style.height).toBe('100%')
    const layout = wrapper.findComponent(BaseChartPlotly).props('layout')
    expect(layout.yaxis.type).toBe('log')
    expect(layout).not.toHaveProperty('height')
  })

  it('takes no height and asks for no resize as its tab comes and goes', async () => {
    const wrapper = mountChart()
    await nextTick()

    expect(ChartMatchTimeseries.props ?? {}).not.toHaveProperty('height')
    app.ui.tab.active = 'sample'
    await nextTick()
    app.ui.tab.active = 'match'
    await nextTick()
    await nextTick()

    expect(container(wrapper).style.height).toBe('100%')
    expect(resize).not.toHaveBeenCalled()
  })
})

describe('ChartMatchTimeseries grid', () => {
  it("draws the theme's grid, and redraws it when the theme changes", async () => {
    app.ui.darkmode.active = true
    try {
      const wrapper = mountChart()
      await nextTick()
      const grids = () => {
        const layout = wrapper.findComponent(BaseChartPlotly).props('layout')
        return [layout.xaxis.gridcolor, layout.yaxis.gridcolor]
      }
      expect(grids()).toEqual([ink.dark.grid, ink.dark.grid])

      app.ui.darkmode.active = false
      await nextTick()
      expect(grids()).toEqual([ink.light.grid, ink.light.grid])
    } finally {
      app.ui.darkmode.active = false
    }
  })
})

// The y axis names the unit the traces were served in, a height on an Orbitrap
// and an area on a TOF, or none where none was served.
describe('ChartMatchTimeseries unit', () => {
  const title = () => mountChart().findComponent(BaseChartPlotly).props('layout').yaxis.title.text

  it('names the served unit', () => {
    served.unit = 'ions/s·ns'
    expect(title()).toBe('Peak intensity [ions/s·ns]')
  })

  it('names none where none was served', () => {
    served.unit = ''
    expect(title()).toBe('Peak intensity')
  })
})
