import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'

// The plot's resize, which the chart calls as the Sample tab comes forward.
const { plotResize } = vi.hoisted(() => ({ plotResize: vi.fn() }))
// The focused peak and the previewed line, as a test sets them before mounting.
// Reactive, so a case can move the focus in a mounted chart.
const focus = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return reactive({ peak: null, preview: null, dark: false, instrument: 'orbitrap', view: 'peak' })
})

// The assignments the chart asks for the focused family's prediction: no row for
// any peak unless a case gives some.
const ledger = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return reactive({ run: null, rows: {} })
})
const { loadDetail, loadEvidence } = vi.hoisted(() => ({
  loadDetail: vi.fn(async () => null),
  loadEvidence: vi.fn(async () => null)
}))

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      peakAssignment: {
        peak: {
          get run() {
            return ledger.run
          },
          forPeak: (peakId) => ledger.rows[peakId] ?? null,
          m0Of: (row) =>
            Object.values(ledger.rows).find(
              (other) => other.peak_assignment_id === row.owner_peak_assignment_id
            ) ?? row,
          loadDetail,
          loadEvidence
        }
      },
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
      spectrumView: {
        get view() {
          return focus.view
        },
        set view(next) {
          focus.view = next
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
vi.mock('@/lib/utils', () => ({ sampleInstrumentType: () => focus.instrument }))
const features = vi.hoisted(() => ({ enabled: true }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return features.enabled
  }
}))
// The boundaries of a stitched spectrum, as the chart's data gives them; none
// for a spectrum of one range.
// The unit the spectrum route served, and the units on the sample's row.
// Reactive, so a case can focus a sample with other units in a mounted chart.
const chartData = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return reactive({
    shapes: undefined,
    unit: 'counts',
    sampleUnits: undefined,
    traces: [],
    pattern: null
  })
})
vi.mock('@/lib/charts/ChartSampleSpectrum/data.js', () => ({
  useChartData: () => ({
    get traces() {
      return chartData.traces
    },
    get pattern() {
      return chartData.pattern
    },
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
    emits: ['click'],
    methods: { resize: plotResize },
    template: '<div><slot name="settings" /><slot name="controls" /></div>'
  }
}))

const { default: ChartSampleSpectrum } =
  await import('@/lib/charts/ChartSampleSpectrum/ChartSampleSpectrum.vue')
const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { ink } = await import('@/lib/charts/colors.js')

// A chart left mounted would go on asking for what a later case focuses.
enableAutoUnmount(afterEach)

describe('ChartSampleSpectrum boundaries', () => {
  const layoutOf = () =>
    mount(ChartSampleSpectrum, {
      global: { directives: { help: {}, tooltip: {} } }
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
      global: { directives: { help: {}, tooltip: {} } }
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
      const layout = mount(ChartSampleSpectrum, {
        global: { directives: { help: {}, tooltip: {} } }
      })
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
  const mountChart = () =>
    mount(ChartSampleSpectrum, { global: { directives: { help: {}, tooltip: {} } } })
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

// Peak zooms to the focused peak, Pattern to every isotope predicted for its
// formula: here a bromide's M0 and its 81Br line, the taller of the two.
describe('ChartSampleSpectrum view', () => {
  const M0 = { peak_id: 'p-1', mz: 258.98, height: 800 }
  const M2 = { peak_id: 'p-2', mz: 260.98, height: 780 }
  const PATTERN = { low: 258.98, high: 260.98 }
  const signal = {
    name: 'Signal',
    x: [200, 258.98, 260, 260.98, 300],
    y: [9000, 790, 500, 770, 7000]
  }
  const peaks = { name: 'Assigned Peak', x: [258.98, 258.98, null], y: [0, 800, null] }
  const envelope = { name: 'Theoretical Peak', x: [260.98, 260.98], y: [0, 1000], customdata: [] }
  const tooltips = []

  const mountChart = () =>
    mount(ChartSampleSpectrum, {
      global: {
        directives: { help: {}, tooltip: (_, { value }) => tooltips.push(value) }
      }
    })
  const layout = (wrapper) => wrapper.findComponent(BaseChartPlotly).props('layout')
  const xRange = (wrapper) => layout(wrapper).xaxis.range
  const near = (range, [low, high]) => {
    expect(range[0]).toBeCloseTo(low)
    expect(range[1]).toBeCloseTo(high)
  }
  const option = (wrapper, name) =>
    wrapper.findAll('[data-testid="spectrum-view"] button').find((b) => b.text() === name)
  const pressed = (wrapper, name) => option(wrapper, name).attributes('aria-pressed')

  beforeEach(() => {
    tooltips.length = 0
    Object.assign(focus, { peak: M0, preview: null, instrument: 'orbitrap', view: 'peak' })
    Object.assign(chartData, {
      pattern: PATTERN,
      traces: [signal, peaks, envelope],
      sampleUnits: undefined
    })
  })
  afterEach(() => {
    features.enabled = true
    Object.assign(focus, { peak: null, preview: null, instrument: 'orbitrap', view: 'peak' })
    Object.assign(chartData, { pattern: null, traces: [], sampleUnits: undefined })
  })

  it.each([
    ['orbitrap', 0.05],
    ['tof', 0.3]
  ])('shows the peak, then its whole pattern, on an %s', async (instrument, half) => {
    focus.instrument = instrument
    const wrapper = mountChart()
    near(xRange(wrapper), [258.98 - half, 258.98 + half])
    expect(layout(wrapper).yaxis.range).toEqual([0, 960])

    await option(wrapper, 'Pattern').trigger('click')
    expect(focus.view).toBe('pattern')
    // A tenth of the pattern's span on either side, or the Peak view's own
    const margin = Math.max(half, 0.2)
    near(xRange(wrapper), [258.98 - margin, 260.98 + margin])
    expect(layout(wrapper).xaxis.autorange).toBe(false)
    // The envelope's taller line, not the signal outside the window
    expect(layout(wrapper).yaxis.range).toEqual([0, 1200])

    await option(wrapper, 'Peak').trigger('click')
    near(xRange(wrapper), [258.98 - half, 258.98 + half])
  })

  it('fits the y axis to the measured signal where that stands taller', () => {
    focus.view = 'pattern'
    chartData.traces = [{ ...signal, y: [9000, 790, 1500, 770, 7000] }, peaks, envelope]
    expect(layout(mountChart()).yaxis.range).toEqual([0, 1800])
  })

  it('fits the y axis to the summed heights on Sum', async () => {
    focus.view = 'pattern'
    chartData.traces = [signal, envelope]
    chartData.sampleUnits = { spectrum_sum: 'ions' }
    const wrapper = mountChart()
    wrapper
      .findComponent({ name: 'ToolbarIntensityScale' })
      .vm.$emit('update:modelValue', { mode: 'sum', max: null, log: false })
    await wrapper.vm.$nextTick()
    expect(layout(wrapper).yaxis.range).toEqual([0, 1000 * 60 * 1.2])
  })

  it('leaves a logarithmic y axis to Plotly, which fits it', async () => {
    focus.view = 'pattern'
    const wrapper = mountChart()
    wrapper
      .findComponent({ name: 'ToolbarIntensityScale' })
      .vm.$emit('update:modelValue', { mode: 'average', max: null, log: true })
    await wrapper.vm.$nextTick()
    expect(layout(wrapper).yaxis).toMatchObject({ type: 'log', range: null, autorange: true })
  })

  it('stays on the chosen side when that is clicked again', async () => {
    const wrapper = mountChart()
    await option(wrapper, 'Peak').trigger('click')
    expect(focus.view).toBe('peak')
  })

  it('gives a lone M0 the width of the Peak view', () => {
    focus.view = 'pattern'
    chartData.pattern = { low: 258.98, high: 258.98 }
    near(xRange(mountChart()), [258.93, 259.03])
  })

  it('turns Pattern off on a peak with no formula, says why, and keeps the choice', async () => {
    focus.view = 'pattern'
    const wrapper = mountChart()
    expect(pressed(wrapper, 'Pattern')).toBe('true')
    expect(option(wrapper, 'Pattern').attributes('disabled')).toBeUndefined()
    expect(tooltips.at(-1)).toBeNull()

    chartData.pattern = null
    focus.peak = { peak_id: 'p-9', mz: 300, height: 10 }
    await wrapper.vm.$nextTick()
    expect(option(wrapper, 'Pattern').attributes('disabled')).toBeDefined()
    expect(pressed(wrapper, 'Peak')).toBe('true')
    expect(tooltips.at(-1)).toMatch(/needs a formula/)
    const described = wrapper.find('[aria-describedby]').attributes('aria-describedby')
    expect(wrapper.find(`[id="${described}"]`).text()).toBe(tooltips.at(-1))
    near(xRange(wrapper), [299.95, 300.05])

    chartData.pattern = PATTERN
    focus.peak = M2
    await wrapper.vm.$nextTick()
    expect(pressed(wrapper, 'Pattern')).toBe('true')
    near(xRange(wrapper), [258.78, 261.18])
  })

  it('asks for a peak where none is focused, and shows the whole spectrum', () => {
    focus.view = 'pattern'
    focus.peak = null
    chartData.pattern = null
    const wrapper = mountChart()
    expect(tooltips.at(-1)).toMatch(/click a peak/)
    expect(layout(wrapper).xaxis.autorange).toBe(true)
  })

  const previewed = (mz) => ({
    mz,
    relative_abundance: 0.1,
    abundance_reference: 1,
    intensity_reference: 800
  })

  it("keeps the window on a previewed isotope, and the user's own zoom with it", async () => {
    focus.view = 'pattern'
    const wrapper = mountChart()
    const { range } = layout(wrapper).xaxis

    focus.preview = previewed(260.98)
    chartData.traces = [...chartData.traces, { name: 'Peak Preview', x: [260.98], y: [80] }]
    await wrapper.vm.$nextTick()
    // The same range object: the layout was not built again, which would
    // have put the window back over a zoom made by hand
    expect(layout(wrapper).xaxis.range).toBe(range)
  })

  it('takes in a previewed line outside the pattern', () => {
    focus.view = 'pattern'
    focus.preview = previewed(262.98)
    near(xRange(mountChart()), [258.58, 263.38])
  })

  it('offers no switch with peak assignment off', () => {
    features.enabled = false
    expect(mountChart().find('[data-testid="spectrum-view"]').exists()).toBe(false)
  })
})

// The prediction is on no list row, and the inspector card, which reads it too, is
// not on screen on Whole batch: the chart is mounted alone here.
describe("ChartSampleSpectrum's request for the prediction", () => {
  const head = { peak_assignment_id: 'a-0', assigned_formula: 'C6H5Br' }
  const isotope = {
    peak_assignment_id: 'a-1',
    owner_peak_assignment_id: 'a-0',
    assigned_formula: 'C6H5Br'
  }
  const mountChart = () =>
    mount(ChartSampleSpectrum, { global: { directives: { help: {}, tooltip: {} } } })

  beforeEach(() => {
    vi.clearAllMocks()
    ledger.run = { engine: 'mascope' }
    ledger.rows = { 'p-1': head, 'p-2': isotope }
    focus.peak = { peak_id: 'p-2', mz: 260.98, height: 780 }
  })
  afterEach(() => {
    features.enabled = true
    ledger.run = null
    ledger.rows = {}
    focus.peak = null
  })

  it("asks for the M0's record with an isotope focused", () => {
    mountChart()
    expect(loadDetail.mock.calls).toEqual([[head]])
    expect(loadEvidence).not.toHaveBeenCalled()
  })

  it('asks for the measurement instead on a sample the batch ledger serves', () => {
    ledger.run = { engine: 'batch' }
    mountChart()
    expect(loadEvidence.mock.calls).toEqual([[head]])
    expect(loadDetail).not.toHaveBeenCalled()
  })

  it('asks for no measurement of a row with no formula', () => {
    ledger.run = { engine: 'batch' }
    ledger.rows = { 'p-2': { peak_assignment_id: 'a-9', assigned_formula: null } }
    mountChart()
    expect(loadEvidence).not.toHaveBeenCalled()
  })

  it("asks for a reagent ion's record, which has an ion formula alone", () => {
    const reagent = { peak_assignment_id: 'a-8', assigned_formula: null, ion_formula: 'Br3-' }
    ledger.rows = { 'p-2': reagent }
    mountChart()
    expect(loadDetail.mock.calls).toEqual([[reagent]])
  })

  it('asks as a peak is focused, and again as its rows are reloaded', async () => {
    focus.peak = null
    const wrapper = mountChart()
    expect(loadDetail).not.toHaveBeenCalled()

    focus.peak = { peak_id: 'p-1', mz: 258.98, height: 800 }
    await wrapper.vm.$nextTick()
    expect(loadDetail).toHaveBeenCalledTimes(1)

    ledger.rows = { 'p-1': { ...head } }
    await wrapper.vm.$nextTick()
    expect(loadDetail).toHaveBeenCalledTimes(2)
  })

  it('leaves a failed request to the http layer', async () => {
    const rejection = Promise.reject(new Error('503'))
    const caught = vi.spyOn(rejection, 'catch')
    loadDetail.mockReturnValueOnce(rejection)
    mountChart()
    expect(caught).toHaveBeenCalledTimes(1)
    await caught.mock.results[0].value
  })

  it('asks for nothing with peak assignment off', () => {
    features.enabled = false
    mountChart()
    expect(loadDetail).not.toHaveBeenCalled()
  })
})
