import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { reactive } from 'vue'

// The time series draws one line per isotopologue of the focused assignment's
// family, each named by its label and m/z. The label counts from the family's
// M0, which for a labelled ion is a bracketed line itself: for the 15N-nitrate
// ion C9H16O7^N- the M0 is [15N]C9H16O7-, and the one line without a bracket,
// C9H16NO7-, is the reagent's unlabelled remainder. Read off the brackets alone,
// the remainder was named "M0" and the ion's own line "[15N]".

let familyRows
let peaks
// The run in view, and the measurements the inspector card loaded, by the M0's
// peak_assignment_id. Reactive, so a test can hand one over after the traces.
const store = reactive({ run: null, evidence: {}, focused: null, dark: false, mechanisms: [] })

vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      sample: { focusedId: 'si-1' },
      ionization: {
        mechanism: {
          get list() {
            return store.mechanisms
          }
        }
      },
      peak: {
        pending: false,
        list: peaks,
        get focused() {
          return store.focused ?? peaks[0]
        }
      },
      peakAssignment: {
        peak: {
          get run() {
            return store.run
          },
          evidenceOf: (id) => store.evidence[id] ?? null,
          forPeak: (id) => familyRows.find((r) => r.sample_peak_id === id) ?? familyRows[0],
          // A new array on every call, as the store's.
          familyOf: () => [...familyRows],
          // The store's family resolution, over the rows this test holds.
          m0Of: (row) =>
            row?.role === 'iso_child'
              ? (familyRows.find((r) => r.peak_assignment_id === row.owner_peak_assignment_id) ??
                row)
              : row
        }
      }
    },
    ui: {
      tab: { active: 'sample' },
      help: { docUrl: (path = '') => `/docs/${path}` },
      darkmode: {
        get active() {
          return store.dark
        }
      }
    }
  })
}))

// Every peak's trace comes back on one shared time axis, so the chart adds its
// family sum as well.
vi.mock('@/api', () => ({
  api: { http: { post: vi.fn(() => Promise.resolve({ time: [0, 1], height: [10, 20] })) } }
}))

// Plotly's figure, reduced to the names of the traces it is handed.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: {
    props: ['id', 'title', 'data', 'layout', 'loading'],
    template:
      '<div><span v-for="trace in data" :key="trace.name" class="trace">{{ trace.name }}</span></div>'
  }
}))

const { default: ChartAssignmentTimeseries } =
  await import('@/lib/charts/ChartAssignmentTimeseries/ChartAssignmentTimeseries.vue')
const { default: Plot } = await import('@/lib/charts/BaseChartPlotly.vue')
const { api } = await import('@/api')
const { glasbey, ink } = await import('@/lib/charts/colors.js')

/** One family row, as the ledger serves it. */
function row(id, mz, isotopeFormula, { role = 'iso_child', ionFormula = 'C9H16O7^N-' } = {}) {
  return {
    peak_assignment_id: id,
    sample_peak_id: `p-${id}`,
    sample_peak_mz: mz,
    role,
    owner_peak_assignment_id: role === 'iso_child' ? 'm0' : null,
    ion_formula: ionFormula,
    isotope_formula: isotopeFormula
  }
}

function mountChart() {
  return mount(ChartAssignmentTimeseries, {
    global: { stubs: { ToggleSwitch: true }, directives: { help: {} } }
  })
}

const namesOf = (wrapper) => wrapper.findAll('.trace').map((trace) => trace.text())

async function traceNames() {
  const wrapper = mountChart()
  await flushPromises()
  return namesOf(wrapper)
}

// A chart left mounted would answer the next test's store changes.
enableAutoUnmount(afterEach)

beforeEach(() => {
  familyRows = []
  peaks = []
  store.run = null
  store.evidence = {}
  store.focused = null
  store.dark = false
  store.mechanisms = []
})

describe('ChartAssignmentTimeseries trace names', () => {
  function seed(rows) {
    familyRows = rows
    peaks = rows.map((r) => ({ peak_id: r.sample_peak_id, mz: r.sample_peak_mz }))
  }

  it('counts a 15N-labelled family from its labelled line, the remainder at 14N', async () => {
    seed([
      row('m0', 251.0903, '[15N]C9H16O7-', { role: 'M0' }),
      row('rem', 250.0932, 'C9H16NO7-'),
      row('13c', 252.0936, '[13C][15N]C8H16O7-')
    ])

    expect(await traceNames()).toEqual(['M0 251.0903', '[14N] 250.0932', '[13C] 252.0936', 'Sum'])
  })

  // An imported run brings its own isotope labels, as free text.
  it('shows a label with markup in it as it was written', async () => {
    seed([{ ...row('m0', 251.0903, null, { role: 'M0' }), isotope_label: '<b>M0</b> & "x"' }])
    const wrapper = mountChart()
    await flushPromises()

    const [line] = wrapper.findComponent(Plot).props('data')
    expect(line.name).toBe('&lt;b&gt;M0&lt;/b&gt; &amp; "x" 251.0903')
    expect(line.hovertemplate).toContain(`<i>${line.name}</i>`)
  })

  // An imported run need not repeat the ion formula on every isotopologue.
  it("reads an isotopologue that names no ion through its M0's", async () => {
    seed([
      row('m0', 251.0903, '[15N]C9H16O7-', { role: 'M0' }),
      row('rem', 250.0932, 'C9H16NO7-', { ionFormula: null })
    ])

    expect(await traceNames()).toEqual(['M0 251.0903', '[14N] 250.0932', 'Sum'])
  })

  // A line assigned by hand stores its isotope formula as its ion, which names
  // no label: it counts from its M0's ion (mascope#3781).
  it('counts a hand line from its M0, not from the ion it stores', async () => {
    seed([
      row('m0', 251.0903, '[15N]C9H16O7-', { role: 'M0' }),
      row('rem', 250.0932, 'C9H16NO7-', { ionFormula: 'C9H16NO7-' }),
      row('13c', 252.0936, '[13C][15N]C8H16O7-', { ionFormula: '[13C][15N]C8H16O7-' })
    ])

    expect(await traceNames()).toEqual(['M0 251.0903', '[14N] 250.0932', '[13C] 252.0936', 'Sum'])
  })

  // With no M0 in the run its formula through its mechanism names the label.
  it('counts a hand line with no M0 through its mechanism', async () => {
    store.mechanisms = [{ ionization_mechanism_id: 'mech-n', ionization_mechanism: '[M+^NO3]-' }]
    const hand = (id, mz, isotope) => ({
      ...row(id, mz, isotope, { ionFormula: isotope }),
      owner_peak_assignment_id: null,
      assigned_formula: 'C9H16O4',
      ionization_mechanism_id: 'mech-n'
    })
    seed([hand('13c', 252.0936, '[13C][15N]C8H16O7-')])
    expect(await traceNames()).toEqual(['[13C] 252.0936'])

    seed([hand('rem', 250.0932, 'C9H16NO7-')])
    expect(await traceNames()).toEqual(['[14N] 250.0932'])
  })

  it('reads an unlabelled 13C line as [13C], whichever ion it stores', async () => {
    seed([
      row('m0', 181.0707, 'C6H13O6+', { role: 'M0', ionFormula: 'C6H13O6+' }),
      row('run', 182.074, '[13C]C5H13O6+', { ionFormula: 'C6H13O6+' }),
      row('hand', 182.0741, '[13C]C5H13O6+', { ionFormula: '[13C]C5H13O6+' })
    ])

    expect(await traceNames()).toEqual(['M0 181.0707', '[13C] 182.0740', '[13C] 182.0741', 'Sum'])
  })

  it('keeps the brackets of an unlabelled family', async () => {
    seed([
      row('m0', 328.6817, 'CHBr4-', { role: 'M0', ionFormula: 'CHBr4-' }),
      row('81br2', 332.6776, '[81Br]2CHBr2-', { ionFormula: 'CHBr4-' })
    ])

    expect(await traceNames()).toEqual(['M0 328.6817', '[81Br]2 332.6776', 'Sum'])
  })
})

// A sample the batch ledger serves: its rows carry no isotope label or formula,
// so the lines are named from the measurement the inspector card took of the
// family on this sample, as the card's Isotope pattern names them.
describe('ChartAssignmentTimeseries on a ledger-served sample', () => {
  /** A ledger row: no isotope label, no isotope formula. */
  function ledgerRow(id, mz, role = 'iso_child') {
    return {
      peak_assignment_id: id,
      sample_peak_id: `p-${id}`,
      sample_peak_mz: mz,
      role,
      owner_peak_assignment_id: role === 'iso_child' ? 'm0' : null,
      ion_formula: 'C10H17N2O^+',
      isotope_formula: null,
      isotope_label: null
    }
  }

  /** The measurement of the family's composition against this sample's peaks. */
  const measurement = {
    peak_assignment_id: 'm0',
    isotopologues: [
      { sample_peak_id: 'p-m1', isotope_label: 'M+1', isotope_formula: '[13C]C9H17N2O+' },
      { sample_peak_id: 'p-m2', isotope_label: 'M+2', isotope_formula: null },
      { sample_peak_id: null, isotope_label: 'M+3', isotope_formula: '[18O]C10H17N2+' }
    ]
  }

  function seedLedger() {
    familyRows = [
      ledgerRow('m0', 185.1172, 'M0'),
      ledgerRow('m1', 186.1206),
      ledgerRow('m2', 187.1214),
      ledgerRow('m4', 189.1)
    ]
    peaks = familyRows.map((r) => ({ peak_id: r.sample_peak_id, mz: r.sample_peak_mz }))
    store.run = { engine: 'batch' }
  }

  beforeEach(() => api.http.post.mockClear())

  it('names the lines from the measurement the store holds', async () => {
    seedLedger()
    store.evidence = { m0: measurement }

    // The M0, a substitution label, an offset label without a formula, and a
    // row the measurement paired to no line, which keeps its m/z.
    expect(await traceNames()).toEqual([
      'M0 185.1172',
      '[13C] 186.1206',
      'M+2 187.1214',
      '189.1000',
      'Sum'
    ])
  })

  it('keeps the m/z without a measurement', async () => {
    seedLedger()

    expect(await traceNames()).toEqual(['185.1172', '186.1206', '187.1214', '189.1000', 'Sum'])
  })

  it('relabels when the measurement arrives, without fetching the traces again', async () => {
    seedLedger()
    const wrapper = mountChart()
    await flushPromises()
    expect(api.http.post).toHaveBeenCalledTimes(4)
    expect(namesOf(wrapper)[1]).toBe('186.1206')

    store.evidence = { m0: measurement }
    await flushPromises()

    expect(namesOf(wrapper)).toEqual([
      'M0 185.1172',
      '[13C] 186.1206',
      'M+2 187.1214',
      '189.1000',
      'Sum'
    ])
    expect(api.http.post).toHaveBeenCalledTimes(4)
  })

  // Plotly redraws on new data, and its redraw resets the user's zoom and
  // brings back a line hidden from the legend. Focusing another line of the
  // same family changes no series and no name, so the plot keeps its data.
  it('hands the plot the same traces when another line of the family is focused', async () => {
    seedLedger()
    store.evidence = { m0: measurement }
    const wrapper = mountChart()
    await flushPromises()
    const before = wrapper.findComponent(Plot).props('data')

    store.focused = peaks[1]
    await flushPromises()

    expect(wrapper.findComponent(Plot).props('data')).toBe(before)
    expect(api.http.post).toHaveBeenCalledTimes(4)
  })

  // The card loads a measurement only for a ledger-served sample; one left in
  // the store from such a view does not rename a run's own lines.
  it("reads no measurement on a run's own rows", async () => {
    seedLedger()
    store.run = { engine: 'run' }
    store.evidence = { m0: measurement }

    expect(await traceNames()).toEqual(['185.1172', '186.1206', '187.1214', '189.1000', 'Sum'])
  })

  it("lets a row's own label win over the measurement", async () => {
    seedLedger()
    familyRows[1].isotope_formula = '[15N]C10H17NO+'
    familyRows[2].isotope_label = 'M+2*'
    store.evidence = { m0: measurement }

    expect(await traceNames()).toEqual([
      'M0 185.1172',
      '[15N] 186.1206',
      'M+2* 187.1214',
      '189.1000',
      'Sum'
    ])
  })
})

// Outside the plot the legend takes its width off it, and the time series no
// longer lines up with the spectrum above it, which has the same margins and no
// legend.
describe('ChartAssignmentTimeseries legend', () => {
  it('sits inside the plot, at its top right', async () => {
    familyRows = [row('m0', 251.0903, '[15N]C9H16O7-', { role: 'M0' })]
    peaks = [{ peak_id: 'p-m0', mz: 251.0903 }]
    const wrapper = mount(ChartAssignmentTimeseries, {
      global: { stubs: { ToggleSwitch: true }, directives: { help: {} } }
    })
    await flushPromises()

    expect(wrapper.findComponent(Plot).props('layout').legend).toEqual({
      x: 1,
      xanchor: 'right',
      y: 1,
      yanchor: 'top'
    })
  })
})

// The lines take the series colours of the theme in use, as the batch charts'
// do: the dark list on the dark theme, the light list otherwise. Each list is
// checked against its own theme's grounds (colors.spec.js), so a line drawn in
// the other theme's list would fall under 3:1 on the ground behind it.
describe('ChartAssignmentTimeseries series colours', () => {
  function seedFamily() {
    familyRows = [
      row('m0', 251.0903, '[15N]C9H16O7-', { role: 'M0' }),
      row('rem', 250.0932, 'C9H16NO7-'),
      row('13c', 252.0936, '[13C][15N]C8H16O7-')
    ]
    peaks = familyRows.map((r) => ({ peak_id: r.sample_peak_id, mz: r.sample_peak_mz }))
  }

  async function lineColours() {
    const wrapper = mountChart()
    await flushPromises()
    return wrapper
      .findComponent(Plot)
      .props('data')
      .filter((trace) => trace.name !== 'Sum')
      .map((trace) => trace.line.color)
  }

  it('draws its lines from the light list on the light theme', async () => {
    seedFamily()
    expect(await lineColours()).toEqual(glasbey.light.slice(0, 3))
  })

  it('draws its lines from the dark list on the dark theme', async () => {
    seedFamily()
    store.dark = true
    expect(await lineColours()).toEqual(glasbey.dark.slice(0, 3))
  })

  it("draws its grid and its Sum line in the theme's colours, and redraws them on a switch", async () => {
    seedFamily()
    store.dark = true
    const wrapper = mountChart()
    await flushPromises()
    const drawn = () => {
      const plot = wrapper.findComponent(Plot)
      const layout = plot.props('layout')
      const sum = plot.props('data').find((trace) => trace.name === 'Sum')
      return [layout.xaxis.gridcolor, layout.yaxis.gridcolor, sum.line.color]
    }
    expect(drawn()).toEqual([ink.dark.grid, ink.dark.grid, ink.dark.sum])

    store.dark = false
    await flushPromises()
    expect(drawn()).toEqual([ink.light.grid, ink.light.grid, ink.light.sum])
  })

  it('changes its colours when the theme changes', async () => {
    seedFamily()
    const wrapper = mountChart()
    await flushPromises()
    store.dark = true
    await flushPromises()
    const colours = wrapper
      .findComponent(Plot)
      .props('data')
      .filter((trace) => trace.name !== 'Sum')
      .map((trace) => trace.line.color)
    expect(colours).toEqual(glasbey.dark.slice(0, 3))
  })
})
