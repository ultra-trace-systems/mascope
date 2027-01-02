import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

// The time series fills its panel, and its Plotly layout names no height: a
// Plotly resize deletes a layout height and autosizes to the container, so a
// container with no height of its own collapses to nothing and the chart with
// it. The chart asks for no resize itself: BaseChartPlotly observes the
// container, which follows the splitter and takes its size when the Match tab
// shows, so neither the splitter's height nor the tab reaches the chart.

const { app, resize, chart } = vi.hoisted(() => ({
  app: {},
  resize: vi.fn(),
  // The traces the chart's store holds, and the unit they were served in; a
  // case can stream its own.
  chart: { traces: [], unit: 'counts' }
}))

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

vi.mock('@/lib/toolbars', () => ({
  ToolbarIntensityScale: {
    name: 'ToolbarIntensityScale',
    props: ['modelValue', 'sumOffered'],
    template: '<span />'
  }
}))
vi.mock('@/lib/charts/ChartMatchTimeseries/data.js', () => ({
  useChartData: () => chart
}))
// The figure is Plotly's; the stub keeps the layout it was handed and counts
// any resize asked of it.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'data', 'layout'],
    methods: { resize, resetZoom: () => {} },
    template: '<div class="plot"><slot name="settings" /></div>'
  }
}))

const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { glasbey, ink } = await import('@/lib/charts/colors.js')
const { default: ChartMatchTimeseries } =
  await import('@/lib/charts/ChartMatchTimeseries/ChartMatchTimeseries.vue')

// The scale is reactive, as the app's is: the chart turns its log axis on by
// setting `log` on the scale it was handed when it mounts, and test-utils no
// longer makes a plain object prop deeply reactive.
function mountChart(props = {}) {
  return mount(ChartMatchTimeseries, {
    props: {
      modelValue: reactive({ mode: 'average', max: null, log: false }),
      sumOffered: true,
      ...props
    }
  })
}

/** The element the chart fills, the plot stub's parent, and the figure around it. */
const container = (wrapper) => wrapper.find('.plot').element.parentElement
const figure = (wrapper) => container(wrapper).parentElement

enableAutoUnmount(afterEach)

beforeEach(() => {
  resize.mockClear()
  app.ui.tab.active = 'match'
  app.ui.darkmode.active = false
  chart.traces = [{ name: 'M0', x: [0, 1], y: [1, 2] }]
  chart.unit = 'counts'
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

// The backend colours each isotope from one list for both themes, so the chart
// recolours each by the theme in use, from the isotope's index: the colour the
// spectra give it (#3874).
describe('ChartMatchTimeseries colours', () => {
  /** An isotope's time series as the backend sends it. */
  const series = (name, index, { key = true } = {}) => ({
    name,
    ...(key ? { isotope_index: index } : {}),
    type: 'scatter',
    mode: 'lines',
    line: { color: 'rgb(1,2,3)' },
    fill: 'tozeroy',
    fillcolor: 'rgba(1,2,3,.3)',
    x: [0, 1],
    y: [1, 2]
  })
  // The family's sum, which carries no index and keeps its grey.
  const sum = () => ({
    name: 'sum',
    line: { color: 'rgb(136, 136, 136)' },
    fill: 'tozeroy',
    fillcolor: 'rgba(136, 136, 136, .3)',
    x: [0, 1],
    y: [2, 4]
  })

  /** Each trace's line and fill colours by name, as the chart hands them to Plotly. */
  const drawn = (wrapper) =>
    Object.fromEntries(
      wrapper
        .findComponent(BaseChartPlotly)
        .props('data')
        .map((trace) => [trace.name, [trace.line.color, trace.fillcolor]])
    )

  it.each(['light', 'dark'])("draws each isotope from the %s theme's list", async (theme) => {
    app.ui.darkmode.active = theme === 'dark'
    chart.traces = [series('M0', 0), series('M1', 1), sum()]
    const wrapper = mountChart()
    await nextTick()

    expect(drawn(wrapper)).toEqual({
      M0: [glasbey[theme][2], `${glasbey[theme][2]}4d`],
      M1: [glasbey[theme][3], `${glasbey[theme][3]}4d`],
      sum: ['rgb(136, 136, 136)', 'rgba(136, 136, 136, .3)']
    })
  })

  it('recolours the isotopes when the theme changes', async () => {
    chart.traces = [series('M0', 0)]
    const wrapper = mountChart()
    await nextTick()
    expect(drawn(wrapper).M0[0]).toBe(glasbey.light[2])

    app.ui.darkmode.active = true
    await nextTick()
    expect(drawn(wrapper).M0[0]).toBe(glasbey.dark[2])
  })

  it('colours the summed scale too, in reverse order', async () => {
    chart.traces = [series('M0', 0), series('M1', 1)]
    const wrapper = mount(ChartMatchTimeseries, {
      props: {
        modelValue: reactive({ mode: 'sum', max: null, log: false }),
        sumOffered: true
      }
    })
    await nextTick()

    const traces = wrapper.findComponent(BaseChartPlotly).props('data')
    expect(traces.map((trace) => [trace.name, trace.line.color])).toEqual([
      ['M1', glasbey.light[3]],
      ['M0', glasbey.light[2]]
    ])
    // The summed scale keeps the fill, the average one drops it.
    expect(traces[0].fill).toBe('tozeroy')
  })

  it('draws a trace of a backend without the key as it came', async () => {
    app.ui.darkmode.active = true
    chart.traces = [series('M0', 0, { key: false })]
    const wrapper = mountChart()
    await nextTick()

    expect(drawn(wrapper).M0).toEqual(['rgb(1,2,3)', 'rgba(1,2,3,.3)'])
  })
})

// The y axis names the unit the traces were served in, a height on an Orbitrap
// and an area on a TOF, or none where none was served.
describe('ChartMatchTimeseries unit', () => {
  const title = () => mountChart().findComponent(BaseChartPlotly).props('layout').yaxis.title.text

  it('names the served unit', () => {
    chart.unit = 'ions/s·ns'
    expect(title()).toBe('Peak intensity [ions/s·ns]')
  })

  it('names none where none was served', () => {
    chart.unit = ''
    expect(title()).toBe('Peak intensity')
  })
})

// The Match tab says whether its charts offer the Sum mode; their one switch is
// in this chart's settings.
describe('ChartMatchTimeseries scale switch', () => {
  it.each([true, false])('passes on whether Sum is offered: %s', (sumOffered) => {
    const toolbar = mountChart({ sumOffered }).findComponent({ name: 'ToolbarIntensityScale' })
    expect(toolbar.props('sumOffered')).toBe(sumOffered)
  })
})
