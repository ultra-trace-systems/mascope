import { describe, it, expect, beforeEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import { ink } from '@/lib/charts/colors.js'

// The theoretical envelope of the focused peak's assignment: a circle at each
// member's predicted m/z and height, recovered from the row's stored errors.
// A lone M0, whose assignment has no isotopologue row, is drawn too: its one
// circle beside the measured stick is how its m/z error is judged by eye.
// Heights are the members' measured sticks, not their stored intensities,
// which on a TOF are areas and would put the envelope above the trace.
// Rows are shaped as the API sends them: the peak list keys a peak by a
// numeric `peak_id`, an assignment row by its string `sample_peak_id`.
// A line the run expected the spectrum to show and found no peak for (step
// 3.4e) is drawn from the prediction its M0's record carries, as an empty
// circle at its predicted m/z and the M0's height times its share.

const get = vi.fn()
vi.mock('@/api', () => ({ api: { http: { get: (...args) => get(...args) } } }))

const app = vi.hoisted(() => ({ current: null }))
vi.mock('@/stores', () => ({ useApp: () => app.current }))
vi.mock('@/lib/panes', () => ({ usePreview: () => ({ peak: null }) }))
const features = vi.hoisted(() => ({ enabled: true }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return features.enabled
  }
}))

const spectrum = {
  mz: [100, 101, 102],
  intensity: [0, 0, 0],
  intensity_unit: 'counts/s',
  segments: null,
  runs: null
}

const m0 = {
  peak_assignment_id: 'a-0',
  sample_peak_id: '7',
  sample_peak_mz: 100.001,
  sample_peak_intensity: 2000,
  mz_error_ppm: 10,
  abundance_error: null
}
const m1 = {
  peak_assignment_id: 'a-1',
  sample_peak_id: '8',
  owner_peak_assignment_id: 'a-0',
  sample_peak_mz: 101.004,
  sample_peak_intensity: 220,
  mz_error_ppm: -5,
  abundance_error: 0.1
}

let chart
// The M0's detail, as the store caches it once the inspector has fetched it.
let details
// The run on view, and the inspector's on-demand measurement by M0 id.
let run
let evidence

const open = async (family, peaks = [], focused = m0, dark = false) => {
  const rows = new Map(family.map((row) => [row.sample_peak_id, row]))
  app.current = reactive({
    data: {
      sample: { focusedId: null },
      peak: {
        pending: false,
        list: peaks,
        segments: null,
        focused: {
          peak_id: Number(focused.sample_peak_id),
          mz: focused.sample_peak_mz,
          height: focused.sample_peak_intensity
        }
      },
      peakAssignment: {
        peak: {
          run,
          forPeak: (peakId) => rows.get(String(peakId)) ?? null,
          m0Of: () => family[0],
          familyOf: () => family,
          detailOf: (id) => details.get(id) ?? null,
          evidenceOf: (id) => evidence.get(id) ?? null
        }
      }
    },
    ui: { chart: { register: vi.fn() }, darkmode: { active: dark } }
  })
  get.mockResolvedValue(spectrum)
  const { useChartData } = await import('@/lib/charts/ChartSampleSpectrum/data.js')
  chart = useChartData()
  app.current.data.sample.focusedId = 's-1'
  await vi.waitFor(() => expect(chart.loading).toBe(false))
  await nextTick()
}

const envelope = () => chart.traces.filter((trace) => trace.name === 'Theoretical Peak')
const notFound = () => chart.traces.filter((trace) => trace.name === 'Not Found Peak')

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  features.enabled = true
  details = new Map()
  run = { peak_assignment_run_id: 'r-1' }
  evidence = new Map()
})

describe('the theoretical envelope of the focused peak', () => {
  it('draws a lone M0 as one circle at its predicted m/z and height', async () => {
    await open([m0])

    expect(envelope()).toHaveLength(1)
    const [trace] = envelope()
    expect(trace.x).toHaveLength(3)
    expect(trace.x[0]).toBeCloseTo(100.001 / (1 + 10 / 1e6), 9)
    expect(trace.x[1]).toBe(trace.x[0])
    expect(trace.y).toEqual([0, 2000, null])
  })

  it('draws one circle per member of a family', async () => {
    await open([m0, m1])

    const [trace] = envelope()
    expect(trace.x.filter((x) => x != null)).toHaveLength(4)
    expect(trace.x[3]).toBeCloseTo(101.004 / (1 - 5 / 1e6), 9)
    expect(trace.y[4]).toBeCloseTo(220 / 1.1, 9)
  })

  // A TOF: each stored intensity is the peak's area, 4x its measured height
  const tofPeaks = [
    { peak_id: 7, mz: m0.sample_peak_mz, height: 500, area: 2000 },
    { peak_id: 8, mz: m1.sample_peak_mz, height: 50, area: 220 }
  ]

  it('draws each member at its measured height, not its stored intensity', async () => {
    await open([m0, m1], tofPeaks)

    const [trace] = envelope()
    expect(trace.y[1]).toBeCloseTo(500, 9)
    expect(trace.y[4]).toBeCloseTo(50 / 1.1, 9)
  })

  it("draws a member whose peak is not in the list at the M0's height per intensity", async () => {
    await open([m0, m1], tofPeaks.slice(0, 1))

    const [trace] = envelope()
    expect(trace.y[1]).toBeCloseTo(500, 9)
    expect(trace.y[4]).toBeCloseTo((220 * (500 / 2000)) / 1.1, 9)
  })

  it("borrows the M0's height per intensity when an isotopologue is focused", async () => {
    await open([m0, m1], tofPeaks.slice(0, 1), m1)

    const [trace] = envelope()
    expect(trace.y[4]).toBeCloseTo((220 * (500 / 2000)) / 1.1, 9)
  })
})

describe('the lines the run did not find', () => {
  const record = (lines) => ({ provenance: { predicted_envelope: { lines } } })
  const absent = { line: '81Br', predicted_mz: 101.998, predicted_share: 0.97, state: 'absent' }
  const found = { line: '13C', predicted_mz: 101.004, predicted_share: 0.11, state: 'found' }

  it('draws a line not found as an empty circle at its predicted m/z and height', async () => {
    details.set('a-0', record([found, absent]))
    await open([m0, m1])

    const [trace] = notFound()
    expect(trace.mode).toBe('markers')
    expect(trace.marker.symbol).toBe('circle-open')
    expect(trace.x).toEqual([101.998])
    expect(trace.y[0]).toBeCloseTo(2000 * 0.97, 9)
    expect(trace.customdata[0][3]).toBe('not found')
    // The found line keeps its stick, recovered from its row.
    expect(envelope()).toHaveLength(1)
  })

  it("draws it at the M0's measured height, not its stored intensity", async () => {
    details.set('a-0', record([absent]))
    await open([m0], [{ peak_id: 7, mz: m0.sample_peak_mz, height: 500, area: 2000 }])

    expect(notFound()[0].y[0]).toBeCloseTo(500 * 0.97, 9)
  })

  it('names a line only an artifact sat on as not tested', async () => {
    details.set('a-0', record([{ ...absent, state: 'untestable', untestable: 'artifact' }]))
    await open([m0])

    expect(notFound()[0].customdata[0][3]).toBe('not tested')
  })

  it("reads the M0's record when one of its isotopologues is focused", async () => {
    details.set('a-0', record([absent]))
    details.set('a-1', record([{ ...absent, predicted_mz: 103.0 }]))
    await open([m0, m1], [], m1)

    expect(notFound()[0].x).toEqual([101.998])
  })

  it('draws no line of an M0 with no height to scale it by', async () => {
    details.set('a-0', record([absent]))
    await open([{ ...m0, sample_peak_intensity: null }, m1], [], m1)

    expect(notFound()).toHaveLength(0)
  })

  it('draws nothing more where the run asked the spectrum nothing', async () => {
    details.set('a-0', record([found]))
    await open([m0, m1])
    expect(notFound()).toHaveLength(0)

    details.clear()
    await open([m0, m1])
    expect(notFound()).toHaveLength(0)
    expect(envelope()).toHaveLength(1)
  })
})

describe('the envelope of a sample the batch ledger serves', () => {
  // The ledger's rows store no errors: read as a run's, each circle would sit
  // on its measured stick and be called theoretical.
  const bare = (row) => ({ ...row, mz_error_ppm: null, abundance_error: null })
  const measured = {
    peak_assignment_id: 'a-0',
    mz_error_ppm: 10,
    abundance_error: 0,
    isotopologues: [{ sample_peak_id: '8', mz_error_ppm: -5, abundance_error: 0.1 }]
  }
  beforeEach(() => {
    run = { peak_assignment_run_id: 'fold-s-1', engine: 'batch' }
  })

  it('draws nothing until the inspector has measured the pattern', async () => {
    await open([bare(m0), bare(m1)])

    expect(envelope()).toHaveLength(0)
  })

  it('places each circle by the measured errors, and calls it predicted', async () => {
    evidence.set('a-0', measured)
    await open([bare(m0), bare(m1)])

    const [trace] = envelope()
    expect(trace.x[0]).toBeCloseTo(100.001 / (1 + 10 / 1e6), 9)
    expect(trace.x[3]).toBeCloseTo(101.004 / (1 - 5 / 1e6), 9)
    expect(trace.y[4]).toBeCloseTo(220 / 1.1, 9)
    expect(trace.hovertemplate).toContain(
      '<i>Predicted, not measured in this sample by a run of its own</i>'
    )
    expect(trace.hovertemplate).not.toContain('Theoretical')
  })

  it('leaves out a line the measurement has no numbers for', async () => {
    evidence.set('a-0', { ...measured, isotopologues: [] })
    await open([bare(m0), bare(m1)])

    const [trace] = envelope()
    expect(trace.x.filter((x) => x != null)).toHaveLength(2)
  })

  it("draws no circle where the ion's most abundant line found no peak", async () => {
    // The measurement serves the mass errors and no abundance error: nothing
    // says how tall the predicted line is, as the -1 it served before drew none.
    evidence.set('a-0', {
      ...measured,
      abundance_error: null,
      isotopologues: [{ sample_peak_id: '8', mz_error_ppm: -5, abundance_error: null }]
    })
    await open([bare(m0), bare(m1)])

    expect(envelope()).toHaveLength(0)
  })

  it("keeps a run's own rows and their hover as they were", async () => {
    run = { peak_assignment_run_id: 'r-1', engine: 'mascope' }
    evidence.set('a-0', { ...measured, mz_error_ppm: 99 })
    await open([m0, m1])

    const [trace] = envelope()
    expect(trace.x[0]).toBeCloseTo(100.001 / (1 + 10 / 1e6), 9)
    expect(trace.hovertemplate).toContain('<i>Theoretical</i>')
  })
})

describe("the spectrum's colours", () => {
  // Each is its theme's, from `ink` in colors.js (MAS-159).
  const peaks = [
    { peak_id: 7, mz: 100.001, height: 2000, area: 1 },
    { peak_id: 8, mz: 101.004, height: 220, area: 1 },
    { peak_id: 9, mz: 102.002, height: 50, area: 1 }
  ]
  const tiered = [
    { ...m0, tier: 'assigned' },
    { ...m1, tier: 'candidate' },
    {
      ...m1,
      peak_assignment_id: 'a-2',
      sample_peak_id: '9',
      sample_peak_mz: 102.002,
      tier: 'below_assignability'
    }
  ]
  const colourOf = (name) => chart.traces.find((trace) => trace.name === name)

  it.each(['light', 'dark'])(
    'draws each tier, the focused peak and the envelope in %s',
    async (theme) => {
      details.set('a-0', {
        provenance: {
          predicted_envelope: {
            lines: [{ line: '81Br', predicted_mz: 101.998, predicted_share: 0.97, state: 'absent' }]
          }
        }
      })
      await open(tiered, peaks, m0, theme === 'dark')
      const colours = ink[theme]

      expect(colourOf('Assigned').line.color).toBe(colours.tiers.assigned)
      expect(colourOf('Candidate').line.color).toBe(colours.tiers.candidate)
      expect(colourOf('Below assignability').line.color).toBe(colours.tiers.below_assignability)
      expect(colourOf('Focused Peak').line.color).toBe(colours.focusedPeak)
      expect(colourOf('Theoretical Peak').line.color).toBe(colours.theoretical)
      expect(colourOf('Theoretical Peak').marker.color).toBe(colours.theoretical)
      expect(colourOf('Not Found Peak').marker.color).toBe(colours.theoretical)
    }
  )

  it('draws a reagent and an unassigned peak in their own colours', async () => {
    const roles = [
      { ...m0, tier: 'assigned', role: 'reagent' },
      { ...m1, tier: 'rejected' }
    ]
    await open(roles, peaks.slice(0, 2))

    expect(colourOf('Reagent / artifact').line.color).toBe(ink.light.tiers.reagent)
    expect(colourOf('Unassigned').line.color).toBe(ink.light.tiers.unassigned)
  })
})

// What the chart's Pattern view spans: the lines of the inspector's isotope
// list, found, not found or not asked for.
describe('the span of the predicted pattern', () => {
  const named = (row) => ({ ...row, assigned_formula: 'C6H5Br' })
  const record = (predicted_envelope) => ({ provenance: { predicted_envelope } })
  const line = (predicted_mz, predicted_share, state) => ({ predicted_mz, predicted_share, state })

  it("runs over the family's peaks, whichever of them is focused", async () => {
    await open([named(m0), named(m1)], [], named(m1))
    expect(chart.pattern).toEqual({ low: 100.001, high: 101.004 })
  })

  it("takes in a line of the M0's record not found, with an isotope focused", async () => {
    details.set('a-0', record({ lines: [line(101.998, 0.97, 'absent')] }))
    await open([named(m0), named(m1)], [], named(m1))
    expect(chart.pattern).toEqual({ low: 100.001, high: 101.998 })
  })

  it('takes in the lines not tested and the listed ones not asked for', async () => {
    details.set(
      'a-0',
      record({
        lines: [line(99.0, 0.2, 'untestable')],
        not_asked: [line(103.001, 0.002), line(104.002, 0.0002)]
      })
    )
    await open([named(m0)])
    expect(chart.pattern).toEqual({ low: 99.0, high: 103.001 })
  })

  it("takes in a line found on another compound's peak, no row of the family", async () => {
    details.set('a-0', record({ lines: [line(101.998, 0.97, 'found')] }))
    await open([named(m0)])
    expect(chart.pattern).toEqual({ low: 100.001, high: 101.998 })
  })

  // Shares as the measurement serves them: of the tallest isotope, here M+2,
  // against which M0 stands at a half.
  const isotope = (isotope_label, mz, relative_abundance) => ({
    isotope_label,
    mz,
    relative_abundance,
    sample_peak_id: null
  })
  const measurement = {
    isotopologues: [
      isotope('M-2', 98.003, 0.0004),
      isotope('M-1', 99.002, 0.0006),
      isotope('M0', 100.001, 0.5),
      isotope('M+2', 101.998, 1),
      isotope('M+3', 103.001, null)
    ]
  }

  it('takes in the measured isotopes with no peak on a sample the ledger serves', async () => {
    run = { peak_assignment_run_id: 'r-1', engine: 'batch' }
    evidence.set('a-0', measurement)
    await open([named(m0), named(m1)], [], named(m1))
    // 99.002 is over 0.1% of M0, 98.003 under it
    expect(chart.pattern).toEqual({ low: 99.002, high: 101.998 })
  })

  it('runs over the found isotopes until that measurement arrives', async () => {
    run = { peak_assignment_run_id: 'r-1', engine: 'batch' }
    await open([named(m0), named(m1)])
    expect(chart.pattern).toEqual({ low: 100.001, high: 101.004 })
  })

  it('reads no measurement beside the record of a run of its own', async () => {
    run = { peak_assignment_run_id: 'r-1', engine: 'mascope' }
    evidence.set('a-0', measurement)
    await open([named(m0)])
    expect(chart.pattern).toEqual({ low: 100.001, high: 100.001 })
  })

  it('runs over a reagent ion, which has an ion formula alone', async () => {
    await open([
      { ...m0, ion_formula: 'Br3-' },
      { ...m1, ion_formula: 'Br3-' }
    ])
    expect(chart.pattern).toEqual({ low: 100.001, high: 101.004 })
  })

  it('leaves out a family row that has no m/z', async () => {
    await open([named(m0), { ...named(m1), sample_peak_mz: null }])
    expect(chart.pattern).toEqual({ low: 100.001, high: 100.001 })
  })

  it('is null with peak assignment off', async () => {
    features.enabled = false
    await open([named(m0), named(m1)])
    expect(chart.pattern).toBeNull()
  })

  it('is null on a row with no formula', async () => {
    await open([m0])
    expect(chart.pattern).toBeNull()
  })

  it('is null on a peak with no row, and with no peak focused', async () => {
    await open([named(m0)])
    expect(chart.pattern).not.toBeNull()
    app.current.data.peak.focused = { peak_id: 99, mz: 400, height: 1 }
    expect(chart.pattern).toBeNull()
    app.current.data.peak.focused = null
    expect(chart.pattern).toBeNull()
  })
})
