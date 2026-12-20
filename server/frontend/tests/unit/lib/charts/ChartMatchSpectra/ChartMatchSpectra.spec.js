import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

import { monoisotopicIsotope } from '@/lib/chem'
import { glasbey, ink } from '@/lib/charts/colors.js'

// The match tab draws the visualized ion's M0 first and the selected isotope
// beside it, and heads each figure with its isotope's label, counted from that
// same M0. A labelled reagent's atom is bracketed like any substituted isotope,
// so for the 15N-nitrate ion C9H16O7^N- the M0 is [15N]C9H16O7-, and the one
// isotope without a bracket, C9H16NO7-, is the reagent's unlabelled remainder:
// read off the brackets alone it was the "M0", and the ion's own line "[15N]";
// read off the row order, which is the backend's m/z order, it was the figure
// the tab drew first. The isotope rows carry no ion formula; the ion they belong
// to is the visualized one.
//
// Which isotope is the M0 is the store's answer (`visualized.isotopeMain`), so
// the mock derives it with the real rule and these cases read what the chart
// does with it; chem.spec.js pins the rule itself.

let visualized
// The theme the chart mounts in, reactive so a case can switch it.
const darkmode = reactive({ active: false })
// The units: the traces' (the stream's), and those on the selected sample's row.
let chartUnit = 'counts'
let sampleUnits

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      sample: { selected: [{ length: 10, intensity_units: sampleUnits }] },
      match: {
        visualized,
        params: {
          uiCategory: () => 0,
          ui: { peak_min_intensity: 0, mz_tolerance: 5, isotope_ratio_tolerance: 0.5 }
        }
      }
    },
    ui: { split: { right: 50 }, darkmode }
  })
}))

vi.mock('@/lib/base', () => ({ BaseMatchTag: true }))
// The figure is Plotly's. The stub renders the names of the traces it was handed,
// so a case can read which slice of the stream each figure got.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'data', 'layout', 'config', 'hideTitle'],
    computed: {
      traceNames() {
        return (this.data ?? []).map((trace) => trace.name).join(',')
      }
    },
    template: '<div class="plot" :data-traces="traceNames" />'
  }
}))

// The spectrum traces arrive per isotope in one flat stream, which the chart
// slices back apart by isotope id. Held here so a case can stream a real one.
let chartTraces
vi.mock('@/lib/charts/ChartMatchSpectra/data.js', () => ({
  useChartData: () => ({
    get traces() {
      return chartTraces
    },
    get unit() {
      return chartUnit
    }
  })
}))

const { default: BaseChartPlotly } = await import('@/lib/charts/BaseChartPlotly.vue')
const { default: ChartMatchSpectra } =
  await import('@/lib/charts/ChartMatchSpectra/ChartMatchSpectra.vue')

/** An isotope row as the match store holds one, in m/z order. */
const isotope = (mz, formula) => ({
  target_isotope_id: formula,
  target_isotope_formula: formula,
  mz,
  match: { sample_peak_intensity: 1000, match_mz_error: 0.4, match_abundance_error: 0.02 }
})

/** The heading of each figure: the ion's M0, then the selected isotope's. */
async function headings() {
  const wrapper = mount(ChartMatchSpectra, {
    props: { sidebarOpen: false, modelValue: { mode: 'average', max: null } },
    global: { stubs: { Tag: true } }
  })
  await wrapper.vm.$nextTick()
  return wrapper.findAll('.spectra-figure h3').map((heading) => heading.text())
}

/** The trace names each figure was handed, in figure order. */
async function figureTraceNames() {
  const wrapper = mount(ChartMatchSpectra, {
    props: { sidebarOpen: false, modelValue: { mode: 'average', max: null } },
    global: { stubs: { Tag: true } }
  })
  await wrapper.vm.$nextTick()
  return wrapper
    .findAll('.plot')
    .map((plot) => plot.attributes('data-traces'))
    .map((names) => (names ? names.split(',') : []))
}

beforeEach(() => {
  darkmode.active = false
  chartTraces = []
  visualized = {
    ion: null,
    isotopes: [],
    isotopeSelected: null,
    // The store's own getter, derived by the rule chem.spec.js pins.
    get isotopeMain() {
      return monoisotopicIsotope(this.isotopes, this.ion?.target_ion_formula)
    }
  }
})

describe('ChartMatchSpectra isotope headings', () => {
  it('counts a 15N-labelled ion from its labelled line, the remainder at 14N', async () => {
    const remainder = isotope(250.0932, 'C9H16NO7-')
    const m0 = isotope(251.0903, '[15N]C9H16O7-')
    visualized.ion = { target_ion_formula: 'C9H16O7^N-' }
    visualized.isotopes = [remainder, m0]
    // The M0 is drawn first whatever is selected, so the remainder is the figure
    // selection adds.
    visualized.isotopeSelected = remainder

    expect(await headings()).toEqual(['M0: 251.0903', '[14N]: 250.0932'])
  })

  it('keeps the brackets of an unlabelled ion', async () => {
    const m0 = isotope(328.6817, 'CHBr4-')
    const tallest = isotope(332.6776, '[81Br]2CHBr2-')
    visualized.ion = { target_ion_formula: 'CHBr4-' }
    visualized.isotopes = [m0, isotope(330.6797, '[81Br]CHBr3-'), tallest]
    visualized.isotopeSelected = tallest

    expect(await headings()).toEqual(['M0: 328.6817', '[81Br]2: 332.6776'])
  })
})

describe('ChartMatchSpectra first figure', () => {
  it("draws a labelled ion's labelled line first, not the lightest isotope", async () => {
    visualized.ion = { target_ion_formula: 'C9H16O7^N-' }
    visualized.isotopes = [
      isotope(250.0932, 'C9H16NO7-'),
      isotope(251.0903, '[15N]C9H16O7-'),
      isotope(252.0936, '[13C][15N]C8H16O7-')
    ]

    expect(await headings()).toEqual(['M0: 251.0903'])
  })

  // The M0 of a bromine cluster is its lightest line, not its tallest, so the
  // figure drawn first is the one position alone already picked.
  it('draws the lightest line of an unlabelled bromine cluster first', async () => {
    visualized.ion = { target_ion_formula: 'CHBr4-' }
    visualized.isotopes = [
      isotope(328.6817, 'CHBr4-'),
      isotope(330.6797, '[81Br]CHBr3-'),
      isotope(332.6776, '[81Br]2CHBr2-')
    ]

    expect(await headings()).toEqual(['M0: 328.6817'])
  })

  // Selecting the M0 itself leaves one figure: the pair is the M0 and whatever
  // else is selected.
  it("draws one figure when the selected isotope is the ion's M0", async () => {
    const m0 = isotope(251.0903, '[15N]C9H16O7-')
    visualized.ion = { target_ion_formula: 'C9H16O7^N-' }
    visualized.isotopes = [isotope(250.0932, 'C9H16NO7-'), m0]
    visualized.isotopeSelected = m0

    expect(await headings()).toEqual(['M0: 251.0903'])
  })

  // An ion whose isotopes name no M0 - nothing to tell the lines apart - falls
  // back to the lightest one, which is where the tab opened before.
  it('falls back to the lightest isotope when none is the M0', async () => {
    visualized.ion = { target_ion_formula: 'C9H16O7^N-' }
    visualized.isotopes = [
      isotope(252.0936, '[13C][15N]C8H16O7-'),
      isotope(253.0937, '[13C]2[15N]C7H16O7-')
    ]

    expect(await headings()).toEqual(['[13C]: 252.0936'])
  })
})

// The traces of every isotope arrive in one flat stream, each isotope's group led
// by a trace carrying its id, and the chart slices the stream back apart by
// finding that lead. Now that the first figure is the ion's M0 rather than the
// stream's first group, the slicing is what says whether the figure drawn under
// the M0's heading holds the M0's spectrum.
describe('ChartMatchSpectra trace slicing', () => {
  /** A trace group as the stream carries one: the lead names the isotope. */
  const group = (isotopeId, count) =>
    Array.from({ length: count }, (_, i) => ({
      name: `${isotopeId}-${i}`,
      ...(i === 0 ? { target_isotope_id: isotopeId } : {})
    }))

  const REMAINDER = 'C9H16NO7-'
  const M0 = '[15N]C9H16O7-'

  beforeEach(() => {
    visualized.ion = { target_ion_formula: 'C9H16O7^N-' }
    visualized.isotopes = [isotope(250.0932, REMAINDER), isotope(251.0903, M0)]
  })

  it("gives the M0's figure the M0's group, not the stream's first", async () => {
    chartTraces = [...group(REMAINDER, 2), ...group(M0, 3)]

    expect(await figureTraceNames()).toEqual([[`${M0}-0`, `${M0}-1`, `${M0}-2`]])
  })

  it('gives each figure its own group when the remainder is selected too', async () => {
    visualized.isotopeSelected = visualized.isotopes[0]
    chartTraces = [...group(REMAINDER, 2), ...group(M0, 3)]

    expect(await figureTraceNames()).toEqual([
      [`${M0}-0`, `${M0}-1`, `${M0}-2`],
      [`${REMAINDER}-0`, `${REMAINDER}-1`]
    ])
  })

  it("draws the M0's figure empty while only another isotope has streamed", async () => {
    chartTraces = group(REMAINDER, 2)

    expect(await figureTraceNames()).toEqual([[]])
  })

  // With no lead trace anywhere, the search for this isotope and the search for
  // the next group both come back -1, and a slice from -1 would hand the figure
  // the stream's last trace under the M0's heading.
  it('draws the figure empty when no trace names an isotope at all', async () => {
    chartTraces = [{ name: 'orphan-a' }, { name: 'orphan-b' }]

    expect(await figureTraceNames()).toEqual([[]])
  })
})

describe('ChartMatchSpectra grid', () => {
  /** Each figure's two grid colours, as the chart hands them to Plotly. */
  async function grids() {
    visualized.ion = { target_ion_formula: 'CHBr4-' }
    visualized.isotopes = [isotope(328.6817, 'CHBr4-'), isotope(330.6797, '[81Br]CHBr3-')]
    visualized.isotopeSelected = visualized.isotopes[1]
    const wrapper = mount(ChartMatchSpectra, {
      props: { sidebarOpen: false, modelValue: { mode: 'average', max: null } },
      global: { stubs: { Tag: true } }
    })
    await wrapper.vm.$nextTick()
    return wrapper
      .findAllComponents(BaseChartPlotly)
      .map((plot) => plot.props('layout'))
      .map((layout) => [layout.xaxis.gridcolor, layout.yaxis.gridcolor])
  }

  it.each(['light', 'dark'])("draws each figure's grid in the %s theme's colour", async (theme) => {
    darkmode.active = theme === 'dark'
    const drawn = await grids()
    expect(drawn).toHaveLength(2)
    expect(drawn).toEqual(drawn.map(() => [ink[theme].grid, ink[theme].grid]))
  })
})

// The backend colours each isotope from one list for both themes and sends the
// matched peak white, so the chart recolours both by the theme in use (#3874).
describe('ChartMatchSpectra colours', () => {
  const M0 = 'CHBr4-'
  const SECOND = '[81Br]CHBr3-'

  /** An isotope's trace group as the backend streams it. */
  const group = (isotopeId, index, { key = true } = {}) => [
    {
      name: `${isotopeId}-profile`,
      target_isotope_id: isotopeId,
      ...(key ? { isotope_index: index } : {}),
      line: { color: 'rgb(1,2,3)' },
      fill: 'tozeroy',
      fillcolor: 'rgba(1,2,3, .3)',
      x: [1, 2],
      y: [3, 4]
    },
    { name: `${isotopeId}-peaks`, line: { color: 'grey' }, x: [1], y: [2] },
    {
      name: `${isotopeId}-matched`,
      mode: 'lines+markers',
      line: { color: 'white' },
      ...(key ? { matched_peak: true } : {}),
      x: [1, 1],
      y: [0, 2]
    },
    { name: `${isotopeId}-target`, line: { color: 'red' }, x: [1, 1], y: [0, 2] }
  ]

  beforeEach(() => {
    visualized.ion = { target_ion_formula: M0 }
    visualized.isotopes = [isotope(328.6817, M0), isotope(330.6797, SECOND)]
    visualized.isotopeSelected = visualized.isotopes[1]
  })

  async function mountChart(mode = 'average') {
    const wrapper = mount(ChartMatchSpectra, {
      props: { sidebarOpen: false, modelValue: { mode, max: null } },
      global: { stubs: { Tag: true } }
    })
    await nextTick()
    return wrapper
  }

  /** Each figure's line colours by trace name, as the chart hands them to Plotly. */
  const colours = (wrapper) =>
    wrapper
      .findAllComponents(BaseChartPlotly)
      .map((plot) =>
        Object.fromEntries(plot.props('data').map((trace) => [trace.name, trace.line.color]))
      )

  it.each(['light', 'dark'])(
    "draws each isotope in the %s theme's list by its index, and the matched peak in its colour",
    async (theme) => {
      darkmode.active = theme === 'dark'
      chartTraces = [...group(M0, 0), ...group(SECOND, 1)]

      expect(colours(await mountChart())).toEqual([
        {
          [`${M0}-profile`]: glasbey[theme][2],
          [`${M0}-peaks`]: 'grey',
          [`${M0}-matched`]: ink[theme].matchedPeak,
          [`${M0}-target`]: 'red'
        },
        {
          [`${SECOND}-profile`]: glasbey[theme][3],
          [`${SECOND}-peaks`]: 'grey',
          [`${SECOND}-matched`]: ink[theme].matchedPeak,
          [`${SECOND}-target`]: 'red'
        }
      ])
    }
  )

  it('fills under each isotope in its colour at 0.3', async () => {
    chartTraces = [...group(M0, 0), ...group(SECOND, 1)]
    const fills = (await mountChart())
      .findAllComponents(BaseChartPlotly)
      .map((plot) => plot.props('data')[0].fillcolor)
    expect(fills).toEqual([`${glasbey.light[2]}4d`, `${glasbey.light[3]}4d`])
  })

  it('recolours the isotopes and the matched peak when the theme changes', async () => {
    chartTraces = [...group(M0, 0)]
    const wrapper = await mountChart()
    const drawn = () => colours(wrapper)[0]
    expect(drawn()[`${M0}-profile`]).toBe(glasbey.light[2])
    expect(drawn()[`${M0}-matched`]).toBe(ink.light.matchedPeak)

    darkmode.active = true
    await nextTick()
    expect(drawn()[`${M0}-profile`]).toBe(glasbey.dark[2])
    expect(drawn()[`${M0}-matched`]).toBe(ink.dark.matchedPeak)
  })

  it('colours the summed scale too', async () => {
    darkmode.active = true
    chartTraces = [...group(M0, 0)]
    const wrapper = await mountChart('sum')
    const [trace] = wrapper.findAllComponents(BaseChartPlotly)[0].props('data')
    expect(trace.line.color).toBe(glasbey.dark[2])
    // And scales it: the sample is 10 s long.
    expect(Array.from(trace.y)).toEqual([30, 40])
  })

  it('draws the traces of a backend without the keys as they came', async () => {
    darkmode.active = true
    chartTraces = [...group(M0, 0, { key: false })]
    expect(colours(await mountChart())[0]).toEqual({
      [`${M0}-profile`]: 'rgb(1,2,3)',
      [`${M0}-peaks`]: 'grey',
      [`${M0}-matched`]: 'white',
      [`${M0}-target`]: 'red'
    })
  })
})

// The y axis names the unit the backend serves: the traces' for the average,
// and the selected sample row's `spectrum_sum` for the sum, the average times
// the sample's length. Neither served, the axis names none.
describe('ChartMatchSpectra unit', () => {
  const title = async (mode) => {
    visualized.isotopes = [isotope(181.0707, 'C6H13O6+')]
    const wrapper = mount(ChartMatchSpectra, {
      props: { sidebarOpen: false, modelValue: { mode, max: null } },
      global: { stubs: { Tag: true } }
    })
    await wrapper.vm.$nextTick()
    return wrapper.findComponent(BaseChartPlotly).props('layout').yaxis.title.text
  }

  it("names the traces' unit for the average", async () => {
    chartUnit = 'ions/s'
    expect(await title('average')).toBe('Signal intensity [ions/s]')
  })

  it("names the sample's sum unit for the sum", async () => {
    sampleUnits = { spectrum_sum: 'counts·s' }
    expect(await title('sum')).toBe('Signal intensity [counts·s]')
  })

  it('names no unit where none is served', async () => {
    chartUnit = ''
    sampleUnits = undefined
    expect(await title('average')).toBe('Signal intensity')
    expect(await title('sum')).toBe('Signal intensity')
  })
})
