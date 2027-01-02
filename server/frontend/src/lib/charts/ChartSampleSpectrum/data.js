import { ref, shallowRef, watch, computed } from 'vue'
import { defineStore } from 'pinia'

import { useApp } from '@/stores'
import { api } from '@/api'
import { usePreview } from '@/lib/panes'
import { peakAssignmentEnabled } from '@/lib/features'
import {
  NOT_ASKED_LIST_FLOOR,
  listableNotAsked,
  notAskedLines,
  notFoundLines,
  notFoundWord,
  predictedLines
} from '@/lib/predictedEnvelope'
import { boundaryShapes, segmentColor, segmentDetail, signalStretches } from '@/lib/segments'
import { chartInk } from '../colors.js'

// Peak coloring by confidence tier for the annotated spectrum. One Plotly trace
// per tier; role reagent/artifact is grouped separately (orthogonal to tier).
// Each takes its theme's colour of its key, `ink.tiers` in ../colors.js.
const TIER_TRACES = [
  { key: 'assigned', name: 'Assigned' },
  { key: 'candidate', name: 'Candidate' },
  { key: 'below_assignability', name: 'Below assignability' },
  { key: 'reagent', name: 'Reagent / artifact' },
  { key: 'unassigned', name: 'Unassigned' }
]

// Which tier bucket a peak falls in, given the run's assignments.
function bucketOf(assignments, peak) {
  const assignment = assignments.forPeak(peak.peak_id)
  if (!assignment) return 'unassigned'
  if (assignment.role === 'reagent' || assignment.role === 'artifact') return 'reagent'
  const tier = assignment.tier
  return tier === 'assigned' || tier === 'candidate' || tier === 'below_assignability'
    ? tier
    : 'unassigned'
}

// Build a vertical-stick Plotly trace for a set of peaks. Three points per peak
// (0 -> height -> gap) so the hover tooltip triggers along the whole marker.
// customdata carries [height, area, mz, formula, segment]; [height, area] also
// lets ChartSampleSpectrum rescale for "average" instead of "sum". The segment
// is named only for a stitched sample (`segments`), whose peaks each come from
// one of several scan ranges.
function peakTrace(name, color, peaks, assignments = null, segments = null) {
  return {
    name,
    type: 'scatter',
    mode: 'lines',
    line: { color },
    x: peaks.map(({ mz }) => [mz, mz, null]).flat(),
    y: peaks.map(({ height }) => [0, height, null]).flat(),
    customdata: peaks
      .map((peak) => {
        const formula = assignments?.forPeak(peak.peak_id)?.assigned_formula ?? ''
        const segment = segments ? segmentDetail(segments, peak.segment) : ''
        const point = [peak.height, peak.area, peak.mz, formula, segment]
        return [point, point, null]
      })
      .flat(),
    hovertemplate:
      [
        `<i>${name}</i>`,
        'mz: <b>%{customdata[2]:.4f}</b>',
        assignments ? 'formula: <b>%{customdata[3]}</b>' : null,
        'height: <b>%{customdata[0]:.3e}</b>',
        'area: <b>%{customdata[1]:.3e}</b>',
        segments ? 'segment: <b>%{customdata[4]}</b>' : null
      ]
        .filter(Boolean)
        .join('<br>') + '<extra></extra>'
  }
}

// What a circle of a sample the batch ledger serves is (the inspector card's
// note says the same, docs/dev/assignment_ledger_and_card.md, section 4.2).
export const LEDGER_PREDICTED = 'Predicted, not measured in this sample by a run of its own'

// A ledger-served family's rows with the errors the inspector's on-demand
// measurement found for them, by the peak each paired to; the M0 carries the
// record's own. A row the measurement has no numbers for reads null, and so
// does one with a mass error and no abundance error: the ion's most abundant
// line found no peak, so nothing says where the predicted height lies.
export function ledgerErrors(record) {
  const byPeak = new Map(
    (record?.isotopologues ?? [])
      .filter((iso) => iso.sample_peak_id != null)
      .map((iso) => [String(iso.sample_peak_id), iso])
  )
  return (row, m0) => {
    if (!record) return null
    const found =
      row.peak_assignment_id === m0?.peak_assignment_id
        ? record
        : byPeak.get(String(row.sample_peak_id))
    if (found?.mz_error_ppm == null || found.abundance_error == null) return null
    return {
      ...row,
      mz_error_ppm: found.mz_error_ppm,
      abundance_error: found.abundance_error
    }
  }
}

// The predicted m/z of every isotope the measurement of a ledger-served family
// holds, those that paired with no peak included, down to the share of M0 the
// inspector's list stops at. The measurement gives each as a share of the
// pattern's tallest isotope, so M0's own share is what they are read against.
function measuredIsotopeMzs(record) {
  const isotopologues = record?.isotopologues ?? []
  const m0Share = isotopologues.find((iso) => iso.isotope_label === 'M0')?.relative_abundance
  return isotopologues
    .filter((iso) => iso.relative_abundance >= NOT_ASKED_LIST_FLOOR * m0Share)
    .map((iso) => iso.mz)
}

export const useChartData = defineStore('chart.sample.spectrum', () => {
  const spectrumData = shallowRef(null)
  const length = ref()
  const unit = ref('')
  const loading = ref(false)

  const app = useApp()
  // The chart colours of the theme in use.
  const ink = computed(() => chartInk(app.ui.darkmode.active))
  const preview = usePreview()

  app.ui.chart.register({
    name: 'ChartSampleSpectrum',
    clear: () => {
      // not needed
    }
  })

  // Watch for sample change - clear data and reset chart
  watch(
    () => app.data.sample.focusedId,
    (sampleId, oldSampleId) => {
      if (sampleId !== oldSampleId) {
        console.debug('🔄 [chart.sample.spectrum] sample changed - resetting chart')
        unload()
      }
      if (sampleId) {
        load()
      }
    }
  )

  const gl = ''

  // load spectrum data
  async function load() {
    const sampleItemId = app.data.sample.focusedId
    // start loading
    loading.value = true
    // get spectrum data from the backend
    spectrumData.value = await api.http.get(`/samples/${sampleItemId}/spectrum`, {
      use: 'read',
      type: 'get_spectrum'
    })

    unit.value = spectrumData.value.intensity_unit
    length.value = spectrumData.value.intensity.length
    loading.value = false
  }

  const mainTraces = computed(() => {
    const traces = []
    // add the spectrum: one trace, or one per run of a stitched spectrum, so
    // that no line joins two scan ranges across the boundary where the signal
    // steps from what one measured to what the next did. Each run is drawn out
    // to its bounds along the baseline, so only m/z no range owns is left empty
    const segments = spectrumData.value?.segments ?? null
    for (const stretch of signalStretches(spectrumData.value)) {
      traces.push({
        name: 'Signal',
        line: {
          color: segmentColor(segments, stretch.segment)
        },
        mode: 'lines',
        // the measured profile: dotted at its samples once zoomed in on them
        markSamples: true,
        type: 'scatter' + gl,
        x: new Float32Array(stretch.mz),
        y: new Float32Array(stretch.intensity),
        hovertemplate:
          [
            '<i>Signal</i>',
            'm/z: <b>%{x:.4f}</b>',
            `intensity: <b>%{y:.3e}</b>`,
            segments ? `segment: <b>${segmentDetail(segments, stretch.segment)}</b>` : null
          ]
            .filter(Boolean)
            .join('<br>') + '<extra></extra>' // use "<extra></extra>" to get rid of extra block from the hoverbox
      })
    }
    // add peak traces, colored by assignment tier
    if (!app.data.peak.pending && app.data.peak.list.length > 0) {
      const assignments = app.data.peakAssignment.peak
      // Tier colouring is part of the peak-centric feature; with it off the
      // spectrum stays the single grey trace even if a run exists from an
      // explicit assignment.
      if (!peakAssignmentEnabled || !assignments.run) {
        // No assignment run: keep the original single grey peak trace.
        traces.push(
          peakTrace('Peak', ink.value.peak, app.data.peak.list, null, app.data.peak.segments)
        )
      } else {
        // Annotated spectrum: one trace per confidence tier.
        for (const { key, name } of TIER_TRACES) {
          const peaks = app.data.peak.list.filter((peak) => bucketOf(assignments, peak) === key)
          if (peaks.length > 0) {
            traces.push(
              peakTrace(name, ink.value.tiers[key], peaks, assignments, app.data.peak.segments)
            )
          }
        }
      }
    }
    return traces
  })

  const focusTrace = computed(() => {
    const focused = app.data.peak.focused
    return focused
      ? [
          {
            name: 'Focused Peak',
            type: 'scatter' + gl,
            mode: 'lines+markers',
            line: {
              color: ink.value.focusedPeak
            },
            x: [focused.mz, focused.mz], // *
            y: [0, focused.height], // *
            customdata: [
              [focused.height, focused.area, focused.mz],
              [focused.height, focused.area, focused.mz]
            ],
            hovertemplate:
              [
                '<i>Peak</i>',
                'mz: <b>%{customdata[2]:.4f}</b>',
                'height: <b>%{customdata[0]:.3e}</b>',
                'area: <b>%{customdata[1]:.3e}</b>'
              ].join('<br>') + '<extra></extra>'
          }
        ]
      : []
  })
  const previewTrace = computed(() =>
    preview.peak
      ? [
          {
            name: 'Peak Preview',
            line: {
              color: ink.value.previewPeak
            },
            mode: 'lines',
            type: 'scatter' + gl,
            x: [...Array(3).keys()].map(() => preview.peak.mz), // *
            y: [...Array(3).keys()].map(
              (index) =>
                (preview.peak.relative_abundance / preview.peak.abundance_reference) *
                preview.peak.intensity_reference *
                (index / 2)
            ),
            hovertemplate: ['<i>Peak</i>', 'mz: <b>%{x:.4f}</b>'].join('<br>') + '<extra></extra>'
          }
        ]
      : []
  )

  // Theoretical isotopologue envelope of the focused assignment, for visual
  // verification against the measured peaks. Position and expected height are
  // recovered from the stored errors: theoretical m/z = measured / (1 + ppm/1e6)
  // and expected height = height / (1 + abundance_error) (= M0 height x
  // predicted relative abundance). Named "…Peak" so the intensity-scale toggle
  // scales it like the measured peaks.
  //
  // The height is the member's own measured stick from the peak list, not its
  // `sample_peak_intensity`: on a TOF the engine scores, and stores, a peak's
  // area, which stands 1.5 to 5.5x above its height (more the heavier the
  // ion), so an envelope drawn from it overshoots the trace. The abundance
  // error is a ratio, so it carries over through each peak's own
  // height/intensity. A member whose peak is not in the list borrows the M0's
  // height/intensity; with neither, the stored intensity is drawn as it is
  // (on an Orbitrap it is the height).
  //
  // Part of the peak-centric feature, like the tier colouring above: assignment
  // rows can exist without the flag (written by the CLI, by processing, or by a
  // prior flag-on deployment), and drawing them would put an unexplained
  // theoretical envelope in a spectrum that opted into nothing.
  //
  // A line the run expected the spectrum to show and found no peak for (step
  // 3.4e) has no row to recover it from, so it is drawn from the prediction its
  // M0 records: an empty circle at its predicted m/z and at the M0's height
  // times its predicted share, with no stick, since nothing was measured there.
  // The record is on the M0's detail, which the chart asks for as a peak is
  // focused (ChartSampleSpectrum.vue); it is read here as the store caches it.
  const envelopeTrace = computed(() => {
    if (!peakAssignmentEnabled) return []
    const focused = app.data.peak.focused
    if (!focused) return []
    const assignments = app.data.peakAssignment.peak
    const assignment = assignments.forPeak(focused.peak_id)
    if (!assignment) return []

    // Every member of the family, a lone M0 with no isotopologue row
    // included: its one circle at the predicted m/z, beside the measured
    // stick, is what lets its m/z error be judged by eye
    const family = assignments.familyOf(assignment)
    // Joined as `forPeak` joins: a row's `sample_peak_id` is the peak's
    // `peak_id`, stringified
    const ids = new Set(family.map((iso) => String(iso.sample_peak_id)))
    const heights = new Map(
      app.data.peak.list
        .filter((peak) => ids.has(String(peak.peak_id)))
        .map((peak) => [String(peak.peak_id), peak.height])
    )
    // A row's measured height per unit of its stored intensity, or null
    const toHeight = (iso) => {
      const height = heights.get(String(iso.sample_peak_id))
      return height != null && iso.sample_peak_intensity > 0
        ? height / iso.sample_peak_intensity
        : null
    }
    const m0 = assignments.m0Of(assignment)
    const m0ToHeight = toHeight(m0) ?? 1
    // A sample the batch ledger serves: its rows store no errors, so read as a
    // run's they would put each "theoretical" circle on the measured stick.
    // The errors come from the measurement taken of the family on focus
    // (`evidenceOf`, through the M0), and a row it gives none for is not drawn
    // until it does. Its circles are the prediction alone: no run of the
    // sample measured it, and the hover says so.
    const ledger = assignments.run?.engine === 'batch'
    const errorsOf = ledger ? ledgerErrors(assignments.evidenceOf?.(m0?.peak_assignment_id)) : null
    const points = family
      .map((row) => {
        const iso = errorsOf ? errorsOf(row, m0) : row
        if (!iso || iso.sample_peak_intensity == null) return null
        const theoreticalMz =
          iso.mz_error_ppm != null
            ? iso.sample_peak_mz / (1 + iso.mz_error_ppm / 1e6)
            : iso.sample_peak_mz
        const denom = 1 + (iso.abundance_error ?? 0)
        if (denom <= 0) return null
        const height = iso.sample_peak_intensity * (toHeight(iso) ?? m0ToHeight)
        return { mz: theoreticalMz, height: height / denom }
      })
      .filter(Boolean)
    // The M0's measured height, the not-found lines' heights are its multiples
    const m0Height =
      m0?.sample_peak_intensity != null ? m0.sample_peak_intensity * m0ToHeight : null
    const missing =
      m0Height != null
        ? notFoundLines(assignments.detailOf?.(m0.peak_assignment_id)?.provenance).map((line) => ({
            mz: line.predicted_mz,
            height: m0Height * line.predicted_share,
            word: notFoundWord(line)
          }))
        : []
    const traces = []
    if (points.length) {
      traces.push({
        name: 'Theoretical Peak',
        type: 'scatter' + gl,
        mode: 'lines+markers',
        line: { color: ink.value.theoretical, width: 1.5 },
        marker: { color: ink.value.theoretical, size: 6, symbol: 'circle-open' },
        x: points.map(({ mz }) => [mz, mz, null]).flat(),
        y: points.map(({ height }) => [0, height, null]).flat(),
        customdata: points
          .map(({ height, mz }) => {
            const point = [height, height, mz]
            return [point, point, null]
          })
          .flat(),
        hovertemplate:
          [
            ledger ? `<i>${LEDGER_PREDICTED}</i>` : '<i>Theoretical</i>',
            'mz: <b>%{customdata[2]:.4f}</b>',
            'expected height: <b>%{customdata[0]:.3e}</b>'
          ].join('<br>') + '<extra></extra>'
      })
    }
    if (missing.length) {
      traces.push({
        name: 'Not Found Peak',
        type: 'scatter' + gl,
        mode: 'markers',
        marker: {
          color: ink.value.theoretical,
          size: 9,
          symbol: 'circle-open',
          line: { width: 1.5 }
        },
        x: missing.map(({ mz }) => mz),
        y: missing.map(({ height }) => height),
        customdata: missing.map(({ height, mz, word }) => [height, height, mz, word]),
        hovertemplate:
          [
            '<i>Theoretical, %{customdata[3]}</i>',
            'mz: <b>%{customdata[2]:.4f}</b>',
            'expected height: <b>%{customdata[0]:.3e}</b>'
          ].join('<br>') + '<extra></extra>'
      })
    }
    return traces
  })

  // The m/z span of the isotope pattern predicted for the focused assignment:
  // its family's peaks, and every isotope the M0's record lists, asked for or
  // not, so that each line of the inspector's list falls inside it. A sample the
  // batch ledger serves has no such record, and its isotopes come from the
  // measurement taken of the family on focus. The measured m/z stands in for the
  // predicted one of a found line, a few ppm away, so the span holds the found
  // lines before either has arrived. A reagent ion has an ion formula alone.
  // Null where there is no formula to predict from.
  const pattern = computed(() => {
    const focused = app.data.peak.focused
    if (!peakAssignmentEnabled || !focused) return null
    const assignments = app.data.peakAssignment.peak
    const assignment = assignments.forPeak(focused.peak_id)
    if (!assignment?.assigned_formula && !assignment?.ion_formula) return null
    const m0 = assignments.m0Of(assignment)
    const provenance = assignments.detailOf?.(m0?.peak_assignment_id)?.provenance
    const measured =
      assignments.run?.engine === 'batch' ? assignments.evidenceOf?.(m0?.peak_assignment_id) : null
    const mzs = [
      ...assignments.familyOf(assignment).map((iso) => iso.sample_peak_mz),
      ...predictedLines(provenance).map((line) => line.predicted_mz),
      ...listableNotAsked(notAskedLines(provenance)).listed.map((line) => line.predicted_mz),
      ...measuredIsotopeMzs(measured)
    ].filter(Number.isFinite)
    return mzs.length ? { low: Math.min(...mzs), high: Math.max(...mzs) } : null
  })

  const traces = computed(() => [
    ...mainTraces.value,
    ...focusTrace.value,
    ...previewTrace.value,
    ...envelopeTrace.value
  ])

  // Where a stitched spectrum's scan ranges meet, as layout shapes
  const shapes = computed(() => boundaryShapes(spectrumData.value?.runs, ink.value.boundary))

  // unload data and switch tab if necessary
  function unload() {
    spectrumData.value = null
    unit.value = ''
  }

  return { traces, shapes, pattern, length, unit, loading }
})
