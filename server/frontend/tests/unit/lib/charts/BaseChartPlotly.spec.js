import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { SRC } from '../../../../scripts/style-literals.js'

// Plotly is stubbed down to the calls BaseChartPlotly makes. A draw leaves two
// things on the graph div that matter here: Plotly's event hook, and the full
// layout, whose x range and plot-area width say how far apart a trace's samples
// land on screen. The cases set the full layout themselves and fire the event
// Plotly would.
const { handlers } = vi.hoisted(() => ({ handlers: {} }))

vi.mock('plotly.js-dist-min', () => ({
  default: {
    newPlot: vi.fn((gd, data, layout) => {
      gd.layout = layout
      gd.on = (event, handler) => {
        handlers[event] = handler
      }
    }),
    react: vi.fn(),
    relayout: vi.fn(),
    update: vi.fn(),
    restyle: vi.fn(),
    Plots: { resize: vi.fn() }
  }
}))

const { default: Plotly } = await import('plotly.js-dist-min')
const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')

/** A measured profile: eleven samples one unit apart, zero at either end. */
const signal = () => ({
  name: 'Signal',
  mode: 'lines',
  markSamples: true,
  line: { color: 'green' },
  x: Float32Array.from({ length: 11 }, (_, i) => i),
  y: Float32Array.from({ length: 11 }, (_, i) => (i === 0 || i === 10 ? 0 : 100))
})

/** A peak marker, which does not ask for its points to be dotted. */
const peak = () => ({ name: 'Peak', mode: 'lines', x: [5, 5], y: [0, 100] })

async function mountChart(data, props = {}) {
  const wrapper = mount(BaseChartPlotly, {
    props: {
      id: 'chart',
      title: 'Chart',
      data,
      layout: { xaxis: { autorange: true }, yaxis: { autorange: true } },
      ...props
    },
    global: { directives: { tooltip: {} } }
  })
  await flushPromises()
  return wrapper
}

/** Plotly having drawn the x axis over `range` across `width` px. */
async function drawn(wrapper, range, width, event = 'plotly_afterplot') {
  wrapper.find('.plot').element._fullLayout = { xaxis: { range }, _size: { w: width } }
  handlers[event]({})
  await flushPromises()
}

/** The traces Plotly was handed last. */
const lastDrawn = () => Plotly.react.mock.calls.at(-1)[1]

/** The layout Plotly was handed last. */
const lastLayout = () => Plotly.react.mock.calls.at(-1)[2]

beforeEach(() => {
  vi.clearAllMocks()
})

describe('BaseChartPlotly sample dots', () => {
  it('draws a profile as a line until the view is known', async () => {
    await mountChart([signal()])

    const [first] = Plotly.newPlot.mock.calls[0][1]
    expect(first.mode).toBe('lines')
    expect(first.marker).toBeUndefined()
  })

  // Ten one-unit gaps across 100 px are 10 px apart; across 50 px, 5 px.
  it('dots the samples once a zoom spreads them far enough apart', async () => {
    const wrapper = await mountChart([signal()])

    await drawn(wrapper, [0, 10], 100)
    expect(lastDrawn()[0].mode).toBe('lines+markers')

    await drawn(wrapper, [0, 100], 100, 'plotly_relayout')
    expect(lastDrawn()[0].mode).toBe('lines')
  })

  it('never hands Plotly the flag that asks for dots', async () => {
    const wrapper = await mountChart([signal()])
    await drawn(wrapper, [0, 10], 100)

    expect(Plotly.newPlot.mock.calls[0][1][0]).not.toHaveProperty('markSamples')
    expect(lastDrawn()[0]).not.toHaveProperty('markSamples')
  })

  it('hands Plotly a trace that does not ask for dots as it was given', async () => {
    const marker = peak()
    const wrapper = await mountChart([signal(), marker])

    await drawn(wrapper, [0, 10], 100)
    expect(lastDrawn()[1]).toEqual(marker)
  })

  it('redraws nothing for a zoom that changes no dots', async () => {
    const wrapper = await mountChart([signal()])
    await drawn(wrapper, [0, 10], 100)
    const draws = Plotly.react.mock.calls.length

    await drawn(wrapper, [0, 9], 100, 'plotly_relayout')
    expect(Plotly.react.mock.calls.length).toBe(draws)
  })

  // Adding dots can widen an autoranged axis, which narrows the gaps a little:
  // the dots stay down to a smaller gap than the one that brought them.
  it('keeps the dots it has for a gap that would not have added them', async () => {
    const between = 55 // 5.5 px gaps, between the two thresholds
    const kept = await mountChart([signal()])
    await drawn(kept, [0, 10], 100)
    await drawn(kept, [0, 10], between)
    expect(lastDrawn()[0].mode).toBe('lines+markers')

    const fresh = await mountChart([signal()])
    await drawn(fresh, [0, 10], between)
    expect(lastDrawn()[0].mode).toBe('lines')
  })
})

describe('BaseChartPlotly layout', () => {
  it('relays a new layout out once, without drawing the chart again', async () => {
    const wrapper = await mountChart([peak()])
    vi.clearAllMocks()

    const layout = { xaxis: { autorange: false, range: [2, 4] }, yaxis: { autorange: true } }
    await wrapper.setProps({ layout })
    await flushPromises()

    expect(Plotly.react).not.toHaveBeenCalled()
    expect(Plotly.relayout).toHaveBeenCalledTimes(1)
    expect(Plotly.relayout.mock.calls[0][1]).toMatchObject(layout)
  })

  it('does not draw the chart again for a new title', async () => {
    const wrapper = await mountChart([peak()])
    vi.clearAllMocks()

    await wrapper.setProps({ title: 'Another chart' })
    await flushPromises()

    expect(Plotly.react).not.toHaveBeenCalled()
  })
})

describe('BaseChartPlotly selection', () => {
  /** What each of `traces` has selected. */
  const selectedOf = (traces) => traces.map((trace) => trace.selectedpoints)

  /** The trace and layout changes of the last update, the selection's draw. */
  const lastUpdate = () => Plotly.update.mock.calls.at(-1).slice(1)

  it('draws the selection from the first draw', async () => {
    await mountChart([peak(), peak()], { selectedPoints: [1] })

    const [, traces, layout] = Plotly.newPlot.mock.calls[0]
    expect(selectedOf(traces)).toEqual([[1], [1]])
    expect(layout.selections).toEqual([])
  })

  // A reload of the batch hands the chart new traces. Drawn without the
  // selection, with the selection restyled back on afterwards, the new data
  // shows unselected in between and the selected points blink.
  it('draws the selection in the same redraw as new data', async () => {
    const wrapper = await mountChart([peak(), peak()], { selectedPoints: [1] })
    vi.clearAllMocks()

    await wrapper.setProps({ data: [peak(), peak()] })
    await flushPromises()

    expect(Plotly.react).toHaveBeenCalledTimes(1)
    expect(selectedOf(lastDrawn())).toEqual([[1], [1]])
    expect(Plotly.restyle).not.toHaveBeenCalled()
    expect(Plotly.update).not.toHaveBeenCalled()
  })

  // A reload restores the selection on the new records in the same tick.
  it('draws new data and a new selection together once', async () => {
    const wrapper = await mountChart([peak(), peak()], { selectedPoints: [1] })
    vi.clearAllMocks()

    await wrapper.setProps({ data: [peak(), peak()], selectedPoints: [0] })
    await flushPromises()

    expect(Plotly.react).toHaveBeenCalledTimes(1)
    expect(selectedOf(lastDrawn())).toEqual([[0], [0]])
    expect(Plotly.update).not.toHaveBeenCalled()
  })

  // Redrawn from the traces, a selection change would put back a trace the
  // user hid from the legend: Plotly keeps that on the traces it holds.
  it('draws a new selection over the data Plotly has', async () => {
    const wrapper = await mountChart([peak()], { selectedPoints: [0] })
    vi.clearAllMocks()

    await wrapper.setProps({ selectedPoints: [0, 1] })
    await flushPromises()

    expect(Plotly.react).not.toHaveBeenCalled()
    expect(lastUpdate()).toEqual([{ selectedpoints: [[0, 1]] }, { selections: [] }])
  })

  // A box select over some traces dims the others; the selection the parent
  // takes from it has to go back on all of them, even when it is the same one.
  it('draws the same selection again when it is given anew', async () => {
    const wrapper = await mountChart([peak()], { selectedPoints: [0] })
    vi.clearAllMocks()

    await wrapper.setProps({ selectedPoints: [0] })
    await flushPromises()

    expect(lastUpdate()).toEqual([{ selectedpoints: [[0]] }, { selections: [] }])
  })

  it('draws no selection once it is cleared', async () => {
    const wrapper = await mountChart([peak()], { selectedPoints: [0] })

    await wrapper.setProps({ selectedPoints: null })
    await flushPromises()
    expect(lastUpdate()).toEqual([{ selectedpoints: [null] }, { selections: [] }])

    // An empty selection would dim every point in Plotly; it means none here.
    await wrapper.setProps({ selectedPoints: [] })
    await flushPromises()
    expect(lastUpdate()).toEqual([{ selectedpoints: [null] }, { selections: [] }])

    await wrapper.setProps({ data: [peak()] })
    await flushPromises()
    expect(lastDrawn()[0]).not.toHaveProperty('selectedpoints')
  })

  it('selects on a copy, leaving the trace it was given alone', async () => {
    const marker = peak()
    await mountChart([marker], { selectedPoints: [0] })

    expect(lastDrawn()[0].selectedpoints).toEqual([0])
    expect(marker).not.toHaveProperty('selectedpoints')
  })

  it('keeps the selection on a dotted trace', async () => {
    const wrapper = await mountChart([signal()], { selectedPoints: [3] })
    await drawn(wrapper, [0, 10], 100)

    expect(lastDrawn()[0].mode).toBe('lines+markers')
    expect(lastDrawn()[0].selectedpoints).toEqual([3])
    expect(lastDrawn()[0]).not.toHaveProperty('markSamples')
  })

  // Real Plotly keeps the traces and layout it was handed and writes a box
  // select into them: the points it took into each trace (none on a trace it
  // missed), its outline into the layout. Left there, the next redraw draws the
  // box again, whatever selection the parent has moved on to.
  describe('after a box select', () => {
    /** A box select over `points` of the first trace, as Plotly leaves it. */
    function boxSelect(points) {
      lastDrawn().forEach((trace, i) => (trace.selectedpoints = i === 0 ? [...points] : []))
      lastLayout().selections = [{ type: 'rect', x0: 0, x1: 1, y0: 0, y1: 1 }]
      handlers.plotly_selected({ points: points.map((pointIndex) => ({ pointIndex })) })
    }

    /** A redraw from the traces Plotly already has, as after a reload that changed none. */
    async function redrawInPlace(wrapper) {
      await wrapper.setProps({ data: [...wrapper.props('data')] })
      await flushPromises()
    }

    it('draws the selection the parent moves on to, not the box', async () => {
      const marker = peak()
      const wrapper = await mountChart([marker, peak()])

      boxSelect([3])
      expect(wrapper.emitted('select').at(-1)).toEqual([{ points: [3] }])
      await wrapper.setProps({ selectedPoints: [3] })
      await flushPromises()
      await wrapper.setProps({ selectedPoints: [8] })
      await flushPromises()
      expect(lastUpdate()).toEqual([{ selectedpoints: [[8]] }, { selections: [] }])

      await redrawInPlace(wrapper)
      expect(selectedOf(lastDrawn())).toEqual([[8], [8]])
      expect(lastLayout().selections).toEqual([])
      expect(marker).not.toHaveProperty('selectedpoints')
    })

    it('draws no selection once the parent clears it', async () => {
      const marker = peak()
      const wrapper = await mountChart([marker, peak()])

      boxSelect([3])
      await wrapper.setProps({ selectedPoints: [3] })
      await flushPromises()
      await wrapper.setProps({ selectedPoints: null })
      await flushPromises()
      expect(lastUpdate()).toEqual([{ selectedpoints: [null] }, { selections: [] }])

      await redrawInPlace(wrapper)
      expect(selectedOf(lastDrawn())).toEqual([undefined, undefined])
      expect(lastLayout().selections).toEqual([])
      expect(marker).not.toHaveProperty('selectedpoints')
    })
  })
})

// The figure follows its container: one observer on the box the chart fills
// asks Plotly for a resize, which autosizes the chart to it. Plotly's own
// `responsive` is off, or it would answer the same change from the plot div.
// The observer is a stand-in the case drives: `laidOut` is the browser
// reporting the container's new size.
describe('BaseChartPlotly container', () => {
  const observers = []
  class FakeResizeObserver {
    constructor(callback) {
      this.callback = callback
      this.targets = []
      observers.push(this)
    }
    observe(target) {
      this.targets.push(target)
    }
    disconnect() {
      this.targets = []
    }
  }
  const observer = () => observers.at(-1)
  const laidOut = (width, height) =>
    observer().callback([{ target: observer().targets[0], contentRect: { width, height } }])
  /** The container's size as the chart is first drawn. */
  const drawnAt = (width, height) =>
    vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue({ width, height, top: 0, left: 0, right: width, bottom: height })

  beforeEach(() => {
    observers.length = 0
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('watches the box the chart fills', async () => {
    const wrapper = await mountChart([peak()])

    expect(observers).toHaveLength(1)
    expect(observer().targets).toEqual([wrapper.element])
    expect(wrapper.element.contains(wrapper.find('.plot').element)).toBe(true)
  })

  // Plotly draws the chart at a fixed pixel size with `responsive` off. In a
  // grid or flex parent, such as the app's `figure`, that drawn size is the
  // container's automatic minimum height: the container could grow with its
  // pane but never shrink below the last drawn chart, so the observer would
  // never see it get shorter.
  it('lets its container shrink below the chart it holds', async () => {
    const wrapper = await mountChart([peak()])

    expect(wrapper.element.style.minHeight).toBe('0')
    expect(wrapper.element.style.minWidth).toBe('0')
  })

  it('resizes the chart once when its container changes size', async () => {
    drawnAt(800, 400)
    const wrapper = await mountChart([peak()])

    laidOut(800, 300)

    expect(Plotly.Plots.resize).toHaveBeenCalledTimes(1)
    expect(Plotly.Plots.resize).toHaveBeenCalledWith(wrapper.find('.plot').element)
    // Observed again at the size it was just given: nothing to do.
    laidOut(800, 300)
    expect(Plotly.Plots.resize).toHaveBeenCalledTimes(1)
    laidOut(640, 300)
    expect(Plotly.Plots.resize).toHaveBeenCalledTimes(2)
  })

  // The first observation after observe() reports the size the chart was just
  // drawn at, and a subpixel change is none to Plotly.
  it('draws nothing for a size it already has', async () => {
    drawnAt(800, 400)
    await mountChart([peak()])

    laidOut(800, 400)
    laidOut(800.3, 399.6)

    expect(Plotly.Plots.resize).not.toHaveBeenCalled()
  })

  // A tab behind another has no size; Plotly cannot measure the chart there,
  // and resizes it as the tab comes forward.
  it('leaves a hidden chart alone and resizes it as it shows', async () => {
    drawnAt(0, 0)
    await mountChart([peak()])

    laidOut(0, 0)
    laidOut(800, 0)
    expect(Plotly.Plots.resize).not.toHaveBeenCalled()

    laidOut(800, 400)
    expect(Plotly.Plots.resize).toHaveBeenCalledTimes(1)
  })

  it('leaves a chart that shows again at the size it was drawn at as it is', async () => {
    drawnAt(800, 400)
    await mountChart([peak()])

    laidOut(0, 0)
    laidOut(800, 400)

    expect(Plotly.Plots.resize).not.toHaveBeenCalled()
  })

  it('stops watching when the chart goes', async () => {
    const wrapper = await mountChart([peak()])
    const watching = observer()

    wrapper.unmount()

    expect(watching.targets).toEqual([])
  })

  it("turns Plotly's own resize on the plot div off", async () => {
    await mountChart([peak()])

    expect(Plotly.newPlot.mock.calls.at(-1)[3].responsive).toBe(false)
  })

  // A resize keeps the div Plotly drew in: an empty new one would not be
  // redrawn.
  it('keeps the plot div through a resize', async () => {
    drawnAt(800, 400)
    const wrapper = await mountChart([peak()])
    const before = wrapper.find('.plot').element

    laidOut(640, 300)
    await flushPromises()

    expect(wrapper.find('.plot').element).toBe(before)
  })
})

// A batch chart scoped to a window resets to the window, not to the whole data
// (lib/scope/useWindowRange.js).
describe('BaseChartPlotly resetZoom', () => {
  it('autoranges both axes', async () => {
    const wrapper = await mountChart([signal()])

    wrapper.vm.resetZoom()

    expect(Plotly.relayout).toHaveBeenLastCalledWith(expect.anything(), {
      'xaxis.autorange': true,
      'yaxis.autorange': true
    })
  })

  it('sets the x axis to the range it is given, and autoranges y', async () => {
    const wrapper = await mountChart([signal()])

    wrapper.vm.resetZoom({ xRange: ['2026-01-01 12:00:00', '2026-01-01 12:30:00'] })

    expect(Plotly.relayout).toHaveBeenLastCalledWith(expect.anything(), {
      'xaxis.range': ['2026-01-01 12:00:00', '2026-01-01 12:30:00'],
      'xaxis.autorange': false,
      'yaxis.autorange': true
    })
  })
})

describe('BaseChartPlotly time axes', () => {
  // A figure's layout names its time axes and their zones (FigureRenderer)
  const layout = {
    xaxis: { autorange: true, type: 'date' },
    yaxis: { autorange: true },
    meta: { mascope_time_axes: { xaxis: 'Europe/Helsinki' } }
  }
  const ticked = () => Plotly.relayout.mock.calls.filter(([, patch]) => patch['xaxis.ticktext'])

  it("ticks a figure's time axes at the range and size drawn, again after a redraw", async () => {
    const wrapper = await mountChart([peak()], { layout })
    const plot = wrapper.find('.plot').element
    plot._fullLayout = {
      xaxis: { range: ['2026-10-24T23:30:00', '2026-10-25T01:30:00'], _length: 880 }
    }
    await wrapper.setProps({ data: [peak(), peak()] })
    await flushPromises()
    expect(ticked().at(-1)[1]['xaxis.ticktext']).toEqual([
      '02:30',
      '03:00',
      '03:30',
      '03:00',
      '03:30'
    ])
  })

  it('leaves a chart whose layout names no time axis alone', async () => {
    const wrapper = await mountChart([peak()])
    wrapper.find('.plot').element._fullLayout = {
      xaxis: { range: ['2026-10-24T23:30:00', '2026-10-25T01:30:00'], _length: 880 }
    }
    await wrapper.setProps({ data: [peak(), peak()] })
    await flushPromises()
    expect(ticked()).toEqual([])
  })
})

describe('BaseChartPlotly top-left corner', () => {
  const mountWith = (slots) =>
    mount(BaseChartPlotly, {
      props: { id: 'chart', title: 'Chart', data: [peak()], layout: { xaxis: {}, yaxis: {} } },
      slots,
      global: { directives: { tooltip: {} } }
    })

  it("draws a chart's own controls, beside its settings button or alone", () => {
    const controls = '<i class="mine" />'
    const alone = mountWith({ controls })
    expect(alone.find('.topleft .mine').exists()).toBe(true)
    expect(alone.find('.topleft button').exists()).toBe(false)

    const both = mountWith({ controls, settings: '<b />' })
    expect(both.find('.topleft .mine').exists()).toBe(true)
    expect(both.find('.topleft button').exists()).toBe(true)
  })

  it('is absent where a chart has neither', () => {
    expect(mountWith({}).find('.topleft').exists()).toBe(false)
  })
})

// Plotly draws a log axis's ticks between decades at 0.75 of the tick size, as
// an inline style; the component's own rule lifts them to the 11px floor.
describe('the small ticks of a log axis', () => {
  const source = readFileSync(join(SRC, 'lib', 'charts', 'BaseChartPlotly.vue'), 'utf8')
  const [, selector] = source.match(
    /:deep\((:is\(\.xtick.*)\) \{\s*font-size: var\(--text-sm\) !important;/
  )
  const tick = (axis, size) => {
    const svg = document.createElement('div')
    svg.innerHTML = `<svg><g class="${axis}"><text style="font-size: ${size}px; fill: red">2</text></g></svg>`
    return svg.querySelector('text')
  }

  it.each(['xtick', 'ytick'])('take the small size on %s', (axis) => {
    for (const size of [12, 11]) {
      expect(tick(axis, size * 0.75).matches(selector), `of ${size}px`).toBe(true)
      expect(tick(axis, size).matches(selector), `${size}px itself`).toBe(false)
    }
  })
})
