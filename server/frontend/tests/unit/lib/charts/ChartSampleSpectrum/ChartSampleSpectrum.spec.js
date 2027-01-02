import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'

// The plot's resize, which the chart calls as the Sample tab comes forward.
const { plotResize } = vi.hoisted(() => ({ plotResize: vi.fn() }))
// The focused peak and the previewed line, as a test sets them before mounting.
const focus = vi.hoisted(() => ({ peak: null, preview: null, dark: false }))

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      sample: {
        focused: {
          length: 60,
          get intensity_units() {
            return chartData.sampleUnits
          }
        }
      },
      peak: {
        get focused() {
          return focus.peak
        },
        list: [],
        focus: vi.fn()
      }
    },
    ui: {
      tab: { active: 'sample' },
      darkmode: {
        get active() {
          return focus.dark
        }
      },
      help: { docUrl: (path = '') => `/docs/${path}` }
    }
  })
}))
vi.mock('@/lib/panes', () => ({
  usePreview: () => ({
    get peak() {
      return focus.preview
    }
  })
}))
vi.mock('@/lib/toolbars', () => ({
  ToolbarIntensityScale: {
    name: 'ToolbarIntensityScale',
    props: ['modelValue', 'sumOffered'],
    emits: ['update:modelValue'],
    template: '<span />'
  }
}))
vi.mock('@/lib/utils', () => ({ sampleInstrumentType: () => 'orbitrap' }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))
// The boundaries of a stitched spectrum, as the chart's data gives them; none
// for a spectrum of one range.
// The unit the spectrum route served, and the units on the sample's row.
// Reactive, so a case can focus a sample with other units in a mounted chart.
const chartData = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return reactive({ shapes: undefined, unit: 'counts', sampleUnits: undefined })
})
vi.mock('@/lib/charts/ChartSampleSpectrum/data.js', () => ({
  useChartData: () => ({
    traces: [],
    loading: false,
    shapes: chartData.shapes,
    get unit() {
      return chartData.unit
    }
  })
}))
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'data', 'layout', 'config', 'loading'],
    methods: { resize: plotResize },
    template: '<div><slot name="settings" /></div>'
  }
}))

const { default: ChartSampleSpectrum } =
  await import('@/lib/charts/ChartSampleSpectrum/ChartSampleSpectrum.vue')
const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { ink } = await import('@/lib/charts/colors.js')

describe('ChartSampleSpectrum boundaries', () => {
  const layoutOf = () =>
    mount(ChartSampleSpectrum, {
      global: { directives: { help: {} } }
    })
      .findComponent(BaseChartPlotly)
      .props('layout')

  it('hands the boundaries of a stitched spectrum to the plot', () => {
    chartData.shapes = [{ type: 'line', x0: 67, x1: 67 }]

    expect(layoutOf().shapes).toEqual([{ type: 'line', x0: 67, x1: 67 }])
  })

  it('draws none for a spectrum of one range', () => {
    chartData.shapes = undefined

    expect(layoutOf().shapes).toEqual([])
  })
})

// The view a focused peak zooms to: its m/z window, up to a little over its
// height. A previewed line - a search hit's, or an isotope line the inspector
// found no peak for - moves the window to its own m/z, and the height takes
// in the stick the chart draws for it where that one stands taller.
describe('ChartSampleSpectrum focus', () => {
  const layoutOf = () =>
    mount(ChartSampleSpectrum, {
      global: { directives: { help: {} } }
    })
      .findComponent(BaseChartPlotly)
      .props('layout')
  const PEAK = { peak_id: 'p-1', mz: 258.98, height: 800 }

  it("zooms to the focused peak's window", () => {
    focus.peak = PEAK
    focus.preview = null
    const layout = layoutOf()
    expect(layout.xaxis.range[0]).toBeCloseTo(258.93)
    expect(layout.xaxis.range[1]).toBeCloseTo(259.03)
    expect(layout.yaxis.range).toEqual([0, 960])
  })

  it("moves to a previewed line's m/z, tall enough for its expected stick", () => {
    focus.peak = PEAK
    focus.preview = {
      mz: 260.98,
      relative_abundance: 1.95,
      abundance_reference: 1,
      intensity_reference: 800
    }
    const layout = layoutOf()
    expect(layout.xaxis.range[0]).toBeCloseTo(260.93)
    expect(layout.xaxis.range[1]).toBeCloseTo(261.03)
    expect(layout.yaxis.range[1]).toBeCloseTo(800 * 1.95 * 1.2)
  })

  it("keeps the focused peak's height over a shorter previewed line", () => {
    focus.peak = PEAK
    focus.preview = {
      mz: 260.98,
      relative_abundance: 0.1,
      abundance_reference: 1,
      intensity_reference: 800
    }
    expect(layoutOf().yaxis.range).toEqual([0, 960])
  })
})

describe('ChartSampleSpectrum grid', () => {
  it.each(['light', 'dark'])("draws its grid in the %s theme's colour", (theme) => {
    focus.dark = theme === 'dark'
    try {
      const layout = mount(ChartSampleSpectrum, { global: { directives: { help: {} } } })
        .findComponent(BaseChartPlotly)
        .props('layout')
      expect([layout.xaxis.gridcolor, layout.yaxis.gridcolor]).toEqual([
        ink[theme].grid,
        ink[theme].grid
      ])
    } finally {
      focus.dark = false
    }
  })
})

// The y axis names the unit the backend serves: the spectrum route's for the
// average, and the sample row's `spectrum_sum` for the sum, which is the
// average times the sample's length. Neither served, the axis names none.
describe('ChartSampleSpectrum unit', () => {
  const mountChart = () => mount(ChartSampleSpectrum, { global: { directives: { help: {} } } })
  const title = (wrapper) => wrapper.findComponent(BaseChartPlotly).props('layout').yaxis.title.text
  const toolbar = (wrapper) => wrapper.findComponent({ name: 'ToolbarIntensityScale' })
  const toSum = async (wrapper) => {
    toolbar(wrapper).vm.$emit('update:modelValue', { mode: 'sum', max: null, log: false })
    await wrapper.vm.$nextTick()
  }

  it("names the spectrum route's unit for the average", () => {
    chartData.unit = 'ions/s'
    expect(title(mountChart())).toBe('Signal intensity [ions/s]')
  })

  it("names the sample's sum unit for the sum", async () => {
    chartData.unit = 'ions/s'
    chartData.sampleUnits = { spectrum_sum: 'ions' }
    const wrapper = mountChart()
    await toSum(wrapper)
    expect(title(wrapper)).toBe('Signal intensity [ions]')
  })

  it('names no unit where none is served', async () => {
    chartData.unit = null
    chartData.sampleUnits = undefined
    const wrapper = mountChart()
    expect(title(wrapper)).toBe('Signal intensity')
    await toSum(wrapper)
    expect(title(wrapper)).toBe('Signal intensity')
  })

  // The backend serves an Orbitrap no sum unit
  it.each([
    ['a TOF', { spectrum_sum: 'ions' }, true],
    ['an Orbitrap', { spectrum_sum: null }, false]
  ])('offers Sum by the focused sample: %s', (_, units, offered) => {
    chartData.sampleUnits = units
    expect(toolbar(mountChart()).props('sumOffered')).toBe(offered)
  })

  it('goes back to the average when a sample that has no Sum is focused', async () => {
    chartData.unit = 'ions/s'
    chartData.sampleUnits = { spectrum_sum: 'ions' }
    const wrapper = mountChart()
    await toSum(wrapper)

    chartData.unit = 'counts'
    chartData.sampleUnits = { spectrum_sum: null }
    await wrapper.vm.$nextTick()

    expect(toolbar(wrapper).props('modelValue').mode).toBe('average')
    expect(title(wrapper)).toBe('Signal intensity [counts]')
  })
})
