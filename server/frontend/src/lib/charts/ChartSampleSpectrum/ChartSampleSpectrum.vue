<script setup>
import { ref, reactive, computed, toRaw, useId, watch, watchEffect } from 'vue'

import SelectButton from 'primevue/selectbutton'

import { useApp } from '@/stores'
import { usePreview } from '@/lib/panes'
import { ToolbarIntensityScale } from '@/lib/toolbars'
import { sampleInstrumentType } from '@/lib/utils'
import { axisTitle, sampleUnit } from '@/lib/intensityUnits'
import { peakAssignmentEnabled } from '@/lib/features'
import { VIEW_PATTERN, VIEW_PEAK } from '@/stores/ui/spectrumView'

import BaseChartPlotly from '../BaseChartPlotly.vue'
import { chartInk } from '../colors.js'
import { useSumOffered } from '../sumMode.js'
import { useChartData } from './data.js'

const app = useApp()
// The chart colours of the theme in use.
const ink = computed(() => chartInk(app.ui.darkmode.active))
const data = useChartData()

// Help card for the whole chart. The tier colors deliberately have no on-chart
// legend (showlegend: false below), so this card is where they are named.
const spectrumHelp = peakAssignmentEnabled
  ? {
      message: `
        <h1>Sum Spectrum</h1>
        <p>
        The sample's spectrum: the measured signal in green, with every
        detected peak drawn as a vertical line. Once the sample has an
        assignment run, the peak lines are colored by confidence tier &mdash;
        green assigned, amber candidate, grey-blue below assignability,
        purple reagent / artifact, grey unassigned. Click a peak to focus it:
        the view zooms in, the inspector shows its assignment, and the predicted
        isotope pattern is drawn in crimson with circles at the expected peak
        heights. <b>Peak</b> zooms to the peak alone, <b>Pattern</b> to all the
        isotopes predicted for its formula. Zoomed in, dots mark the points the instrument recorded, about
        three across each peak in an Orbitrap file. A file measured as several
        scan ranges is drawn range by range, with a dotted line where two meet;
        the signal can step there.
        </p>`,
      doc: app.ui.help.docUrl('how-it-works/peak-assignment/#confidence-tiers')
    }
  : {
      message: `
        <h1>Sum Spectrum</h1>
        <p>
        The sample's spectrum: the measured signal in green, with every
        detected peak drawn as a vertical grey line. Click a peak to select it
        and assign a composition below. Zoomed in, dots mark the points the
        instrument recorded, about three across each peak in an Orbitrap file.
        A file measured as several scan ranges is drawn range by range, with a
        dotted line where two meet; the signal can step there.
        </p>`,
      doc: app.ui.help.docUrl('how-it-works/peak-detection/')
    }

const preview = usePreview()

const scale = ref({
  mode: 'average',
  max: null,
  log: false
})
const sumOffered = useSumOffered(
  scale,
  () => (app.data.sample.focused ? [app.data.sample.focused] : []),
  'spectrum_sum'
)

// The unit the backend serves: the spectrum route's for the average, and the
// sample's own for the sum, which is the average times the sample's length
const unit = computed(() =>
  scale.value.mode == 'average' ? data.unit : sampleUnit(app.data.sample.focused, 'spectrum_sum')
)
const sampleLength = computed(() => app.data.sample.focused.length) // duration in seconds

// Half-width of the m/z window the spectrum zooms to on peak focus. Orbitrap
// peaks are far narrower than TOF, so a tight window keeps the selected
// isotopologue centered instead of showing a wide, mostly-empty span.
const mzHalfWindow = computed(() =>
  sampleInstrumentType(app.data.sample.focused) === 'tof' ? 0.3 : 0.05
)

// What the predicted isotopes are read from, asked for as a peak is focused: the
// record on its M0's detail, or on a sample the batch ledger serves, whose rows
// have none, the family measured against the sample. The inspector card asks for
// the same, but it is not on screen on Whole batch. The store caches both and
// shares a request in flight, so the two together fetch each once.
watch(
  () =>
    peakAssignmentEnabled
      ? app.data.peakAssignment.peak.forPeak(app.data.peak.focused?.peak_id)
      : null,
  (assignment) => {
    const assignments = app.data.peakAssignment.peak
    const m0 = assignment && assignments.m0Of(assignment)
    if (!m0) return
    const ledger = assignments.run?.engine === 'batch'
    if (ledger && !m0.assigned_formula) return
    // Failures already toast via the http layer; the found isotopes stay drawn.
    const request = ledger ? assignments.loadEvidence(m0) : assignments.loadDetail(m0)
    request.catch(() => {})
  },
  { immediate: true }
)

// The view a focused peak gets: the peak, or its formula's whole isotope
// pattern. A peak with no formula has no pattern, so it is shown by itself
// whatever the choice, which is kept for the next peak.
const noPatternReason = computed(() => {
  if (data.pattern) return null
  return app.data.peak.focused
    ? 'Pattern needs a formula: this peak has none, so no isotopes are predicted for it'
    : 'Pattern needs a peak with a formula: click a peak to focus it'
})
const view = computed(() => (data.pattern ? app.ui.spectrumView.view : VIEW_PEAK))
const viewOptions = computed(() => [
  { label: 'Peak', value: VIEW_PEAK, disabled: false },
  { label: 'Pattern', value: VIEW_PATTERN, disabled: !data.pattern }
])
const reasonId = useId()

const traces = computed(() =>
  scale.value.mode === 'average'
    ? data.traces
    : data.traces.map((trace) => {
        // Shallow copy with scaled y (and customdata for peak traces);
        // unchanged fields keep sharing the store's arrays
        const newTrace = {
          ...toRaw(trace),
          y: trace.y.map((value) => (value ? value * sampleLength.value : value))
        }
        // For peak traces, scale "customdata" containing [height, area]
        if (newTrace.name.endsWith('Peak')) {
          newTrace.customdata = trace.customdata.map((subarr) => {
            return subarr?.map((value, i) => (i < 2 ? value * sampleLength.value : value))
          })
        }
        return newTrace
      })
)

// The Pattern view's m/z window: every predicted isotope and a margin. A
// previewed line of another formula, a search hit's, widens it where it falls
// outside. Each bound is a number of its own, so that a redraw which leaves the
// window as it was does not undo the user's own zoom.
const patternBounds = computed(() => {
  if (view.value !== VIEW_PATTERN) return null
  const mzs = [data.pattern.low, data.pattern.high]
  if (preview.peak) mzs.push(preview.peak.mz)
  const low = Math.min(...mzs)
  const high = Math.max(...mzs)
  const margin = Math.max(mzHalfWindow.value, 0.1 * (high - low))
  return [low - margin, high + margin]
})
const patternLow = computed(() => patternBounds.value?.[0])
const patternHigh = computed(() => patternBounds.value?.[1])
// The tallest point drawn in that window, signal, peaks and envelope alike
const patternTop = computed(() => {
  let top = 0
  if (!patternBounds.value) return top
  const [low, high] = patternBounds.value
  for (const { x, y } of traces.value) {
    for (let i = 0; i < x.length; i++) {
      if (x[i] >= low && x[i] <= high && y[i] > top) top = y[i]
    }
  }
  return top
})

const zoom = reactive({
  rangeX: null,
  rangeY: null
})

watch(
  () => [scale.value.mode, scale.value.log],
  () => {
    zoom.rangeY = { autorange: true }
  }
)

// The Peak view's window: the peak's m/z, or a previewed line's, and the height
// of the taller of the two
function peakWindow() {
  const mz = preview.peak?.mz ?? app.data.peak.focused.mz
  const factor = scale.value.mode == 'sum' ? sampleLength.value : 1
  // A previewed line is drawn at its expected height, which may stand above
  // the focused peak's: a dibromide's M+2 over its M0, say
  const previewed = preview.peak
    ? (preview.peak.relative_abundance / preview.peak.abundance_reference) *
      preview.peak.intensity_reference
    : null
  return {
    range: [mz - mzHalfWindow.value, mz + mzHalfWindow.value],
    height:
      factor * Math.max(app.data.peak.focused.height, Number.isFinite(previewed) ? previewed : 0)
  }
}

watchEffect(() => {
  if (app.data.peak.focused) {
    const { range, height } =
      view.value === VIEW_PATTERN
        ? { range: [patternLow.value, patternHigh.value], height: patternTop.value }
        : peakWindow()
    zoom.rangeX = { range, autorange: false }
    zoom.rangeY = scale.value.log
      ? { range: null, autorange: true }
      : { range: [0, height * 1.2], autorange: false }
  } else {
    zoom.rangeX = { range: null, autorange: true }
    zoom.rangeY = { range: null, autorange: true }
  }
})

const layout = computed(() => {
  const scaleRangeY =
    scale.value.max && scale.value.max > 0 ? { range: [0, scale.value.max] } : null
  const autorange = { autorange: true }
  const yRange = scaleRangeY ?? zoom.rangeY ?? autorange
  const xRange = zoom.rangeX ?? autorange
  return {
    xaxis: {
      title: { text: 'm/z [Th]' },
      showgrid: true,
      gridcolor: ink.value.grid,
      gridwidth: 1,
      ...xRange
    },
    yaxis: {
      title: { text: axisTitle('Signal intensity', unit.value) },
      showgrid: true,
      rangemode: 'nonnegative',
      gridcolor: ink.value.grid,
      gridwidth: 1,
      type: scale.value.log ? 'log' : 'lin',
      ...yRange
    },
    margin: { l: 60, r: 10, t: 45, b: 50 },
    dragmode: 'zoom',
    showlegend: false,
    // Where a stitched spectrum's scan ranges meet
    shapes: data.shapes ?? []
  }
})

const config = {
  modeBarButtonsToRemove: ['autoScale', 'resetScale2d', 'pan2d']
}
</script>

<template>
  <BaseChartPlotly
    id="ChartSampleSpectrum"
    title="Sum spectrum"
    v-help.bottom="spectrumHelp"
    :data="traces"
    :layout="layout"
    :config="config"
    :loading="data.loading"
    @click="
      (clickData) => {
        if (clickData.event.button === 0) {
          // Focus the closest peak to the clicked m/z value
          if (!app.data.peak.list.length) return
          app.data.peak.focus({
            peak_id: app.data.peak.list.reduce((closest, peak) =>
              Math.abs(peak.mz - clickData.x) < Math.abs(closest.mz - clickData.x) ? peak : closest
            ).peak_id
          })
        }
      }
    "
  >
    <template v-slot:settings>
      <ToolbarIntensityScale v-model="scale" :sumOffered="sumOffered" />
    </template>
    <template v-if="peakAssignmentEnabled" v-slot:controls>
      <span
        v-tooltip.bottom="noPatternReason"
        :aria-describedby="noPatternReason ? reasonId : undefined"
      >
        <SelectButton
          :modelValue="view"
          :options="viewOptions"
          optionLabel="label"
          optionValue="value"
          optionDisabled="disabled"
          :allowEmpty="false"
          size="small"
          aria-label="Spectrum view"
          data-testid="spectrum-view"
          @update:modelValue="(next) => (app.ui.spectrumView.view = next)"
        />
      </span>
      <span v-if="noPatternReason" :id="reasonId" hidden>{{ noPatternReason }}</span>
    </template>
  </BaseChartPlotly>
</template>

<style scoped>
.faded {
  opacity: 0.3;
}
</style>
