import { describe, it, expect, beforeEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import { SEGMENT_COLORS } from '@/lib/segments'
import { ink } from '@/lib/charts/colors.js'

// The spectrum chart's traces. A spectrum stitched from several scan ranges is
// drawn run by run, so that no line joins two ranges across a boundary where
// the signal steps, with a line at each boundary and each run drawn out to it
// along the baseline; a spectrum of one range is the single green trace it has
// always been.

const get = vi.fn()
vi.mock('@/api', () => ({ api: { http: { get: (...args) => get(...args) } } }))

const app = vi.hoisted(() => ({ current: null }))
vi.mock('@/stores', () => ({ useApp: () => app.current }))
const preview = vi.hoisted(() => ({ peak: null }))
vi.mock('@/lib/panes', () => ({ usePreview: () => preview }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))

const segments = [
  { index: 0, key: 'reagent', label: 'm/z 40-138', scans: 5, microscans: 1 },
  { index: 1, key: 'low', label: 'm/z 66-124', scans: 3, microscans: 10 }
]
// A profile as it is stored: a cluster of samples around each peak with a zero
// outside it, and nothing between two clusters
const stitched = {
  mz: [41, 41.5, 42, 80, 80.5, 81, 125, 125.5, 126],
  intensity: [5, 9, 0, 0, 4, 0, 0, 9, 3],
  intensity_unit: 'counts/s',
  segments,
  runs: [
    { segment: 0, mz_lower: 40, mz_upper: 67, from: 0, to: 3 },
    { segment: 1, mz_lower: 67, mz_upper: 122, from: 3, to: 6 },
    { segment: 0, mz_lower: 122, mz_upper: 133, from: 6, to: 9 }
  ]
}
const single = {
  mz: [41, 60, 70],
  intensity: [9, 9, 4],
  intensity_unit: 'counts/s',
  segments: null,
  runs: null
}

let chart

const open = async (spectrum, peak = {}) => {
  app.current = reactive({
    data: {
      sample: { focusedId: null },
      peak: { pending: false, list: [], segments: null, focused: null, ...peak },
      peakAssignment: { peak: { run: null } }
    },
    ui: { chart: { register: vi.fn() }, darkmode: { active: false } }
  })
  get.mockResolvedValue(spectrum)
  const { useChartData } = await import('@/lib/charts/ChartSampleSpectrum/data.js')
  chart = useChartData()
  app.current.data.sample.focusedId = 's-1'
  await vi.waitFor(() => expect(chart.loading).toBe(false))
  await nextTick()
}

const signal = () => chart.traces.filter((trace) => trace.name === 'Signal')

beforeEach(() => {
  preview.peak = null
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
})

describe('the signal of a stitched spectrum', () => {
  it('is one trace per run, so that no line crosses a boundary', async () => {
    await open(stitched)

    expect(signal().map((trace) => [...trace.x])).toEqual([
      [41, 41.5, 42, 67],
      [67, 80, 80.5, 81, 122],
      [122, 125, 125.5, 126]
    ])
    expect(signal().map((trace) => [...trace.y])).toEqual([
      [5, 9, 0, 0],
      [0, 0, 4, 0, 0],
      [0, 0, 9, 3]
    ])
  })

  it('leaves no stretch empty between two runs that meet', async () => {
    await open(stitched)

    const [low, middle, high] = signal()
    expect([low.x.at(-1), middle.x[0]]).toEqual([67, 67])
    expect([middle.x.at(-1), high.x[0]]).toEqual([122, 122])
    expect([low.y.at(-1), middle.y[0], middle.y.at(-1), high.y[0]]).toEqual([0, 0, 0, 0])
  })

  it('draws a segment in one colour wherever it owns a run', async () => {
    await open(stitched)

    expect(signal().map((trace) => trace.line.color)).toEqual([
      SEGMENT_COLORS[0],
      SEGMENT_COLORS[1],
      SEGMENT_COLORS[0]
    ])
  })

  it('names the segment where the signal is hovered', async () => {
    await open(stitched)

    expect(signal()[1].hovertemplate).toContain(
      'segment: <b>m/z 66-124 · 3 scans · 10 microscans</b>'
    )
  })

  it('still dots its samples once zoomed in on them', async () => {
    await open(stitched)

    expect(signal().every((trace) => trace.markSamples)).toBe(true)
  })

  it('has a boundary line where two runs meet', async () => {
    await open(stitched)

    expect(chart.shapes.map((shape) => shape.x0)).toEqual([67, 122])
  })

  it("draws the boundary lines in the charts' boundary colour", async () => {
    await open(stitched)

    expect(chart.shapes.map((shape) => shape.line.color)).toEqual([
      ink.light.boundary,
      ink.light.boundary
    ])
  })
})

describe('the signal of a spectrum of one range', () => {
  it('is the single green trace it has always been', async () => {
    await open(single)

    expect(signal()).toHaveLength(1)
    expect(signal()[0].line.color).toBe('green')
    expect([...signal()[0].x]).toEqual([41, 60, 70])
    expect(signal()[0].hovertemplate).not.toContain('segment')
    expect(chart.shapes).toEqual([])
  })

  it('is read the same from a server that names no segments at all', async () => {
    const { segments: _segments, runs: _runs, ...older } = single
    await open(older)

    expect(signal()).toHaveLength(1)
    expect(chart.shapes).toEqual([])
  })
})

describe('a peak of a stitched sample', () => {
  const peaks = [
    { peak_id: 'p-1', mz: 62, height: 100, area: 10, segment: 0 },
    { peak_id: 'p-2', mz: 80, height: 14, area: 2, segment: 1 }
  ]

  it('says which segment it was measured in where it is hovered', async () => {
    await open(stitched, { list: peaks, segments })

    const trace = chart.traces.find((candidate) => candidate.name === 'Peak')
    expect(trace.hovertemplate).toContain('segment: <b>%{customdata[4]}</b>')
    expect(trace.customdata[0][4]).toBe('m/z 40-138 · 5 scans · 1 microscan')
    expect(trace.customdata[3][4]).toBe('m/z 66-124 · 3 scans · 10 microscans')
    // The intensities the chart rescales stay where it reads them
    expect(trace.customdata[0].slice(0, 3)).toEqual([100, 10, 62])
  })

  it("draws the peaks of a sample with no assignment run in the theme's peak colour", async () => {
    await open(single, { list: peaks, segments: null })

    const trace = chart.traces.find((candidate) => candidate.name === 'Peak')
    expect(trace.line.color).toBe(ink.light.peak)
  })

  it("draws a previewed line in the theme's preview colour", async () => {
    preview.peak = {
      mz: 70,
      relative_abundance: 1,
      abundance_reference: 1,
      intensity_reference: 4
    }
    await open(single)

    const trace = chart.traces.find((candidate) => candidate.name === 'Peak Preview')
    expect(trace.line.color).toBe(ink.light.previewPeak)
  })

  it('names no segment for a sample that has none', async () => {
    const plain = peaks.map((peak) => ({ ...peak, segment: null }))
    await open(single, { list: plain, segments: null })

    const trace = chart.traces.find((candidate) => candidate.name === 'Peak')
    expect(trace.hovertemplate).not.toContain('segment')
  })
})

describe('the errors a ledger-served family reads off its measurement', () => {
  // ``ledgerErrors``: a row of a family the batch ledger serves takes its
  // errors from the inspector's on-demand measurement, by the peak it paired to.
  const m0 = { peak_assignment_id: 'a-0', sample_peak_id: '7' }
  const m2 = { peak_assignment_id: 'a-2', sample_peak_id: '9' }
  const read = async (record) => {
    const { ledgerErrors } = await import('@/lib/charts/ChartSampleSpectrum/data.js')
    const errorsOf = ledgerErrors(record)
    return [errorsOf(m0, m0), errorsOf(m2, m0)]
  }

  it('gives each row its mass and abundance errors where it has both', async () => {
    const [atM0, atM2] = await read({
      mz_error_ppm: 0.8,
      abundance_error: 0.09,
      isotopologues: [{ sample_peak_id: 9, mz_error_ppm: -0.3, abundance_error: -0.02 }]
    })

    expect(atM0).toEqual({ ...m0, mz_error_ppm: 0.8, abundance_error: 0.09 })
    expect(atM2).toEqual({ ...m2, mz_error_ppm: -0.3, abundance_error: -0.02 })
  })

  it("gives no row where the ion's most abundant line found no peak", async () => {
    // A mass error with no abundance error: the predicted height is unknown,
    // so the row gives no predicted point, as the -1 served before gave none.
    const [atM0, atM2] = await read({
      mz_error_ppm: 0.8,
      abundance_error: null,
      isotopologues: [{ sample_peak_id: '9', mz_error_ppm: -0.3, abundance_error: null }]
    })

    expect(atM0).toBeNull()
    expect(atM2).toBeNull()
  })

  it('gives no row without a mass error, or without a measurement', async () => {
    expect(await read({ mz_error_ppm: null, abundance_error: 0, isotopologues: [] })).toEqual([
      null,
      null
    ])
    expect(await read(null)).toEqual([null, null])
  })
})

// The axis names the unit the spectrum route served. Moving to another sample
// forgets it, so the empty chart names no unit while the next spectrum loads,
// nor after that load fails: a TOF sample's ions/s never stands over an
// Orbitrap's spectrum.
describe('the unit of the spectrum', () => {
  it('is the one the route served', async () => {
    await open({ ...single, intensity_unit: 'ions/s' })

    expect(chart.unit).toBe('ions/s')
  })

  it('is forgotten as soon as another sample is focused', async () => {
    await open({ ...single, intensity_unit: 'ions/s' })
    get.mockReturnValue(new Promise(() => {}))

    app.current.data.sample.focusedId = 's-2'
    await nextTick()

    expect(chart.loading).toBe(true)
    expect(chart.unit).toBe('')
  })
})
