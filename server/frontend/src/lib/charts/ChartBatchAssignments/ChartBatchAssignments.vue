<script setup>
import { ref, computed, watch, toRaw, onUnmounted } from 'vue'

import Select from 'primevue/select'
import FloatLabel from 'primevue/floatlabel'
import ProgressSpinner from 'primevue/progressspinner'

import { useApp } from '@/stores'
import { useWindowRange } from '@/lib/scope/useWindowRange'
import { ToolbarDrawMode, ToolbarIntensityScale } from '@/lib/toolbars'
import { axisTitle, sampleUnit, sharedUnit } from '@/lib/intensityUnits'

import BaseChartPlotly from '../BaseChartPlotly.vue'
import { chartInk } from '../colors.js'
import { useSelectedSamplePoints } from '../selection'
import { useSumOffered } from '../sumMode.js'
import { focusSamplePeak, useSampleScroller } from '@/lib/panes/PaneBrowserSample/stores'
import { useChartAssignmentsData } from './data'

const app = useApp()
// The chart colours of the theme in use.
const ink = computed(() => chartInk(app.ui.darkmode.active))
const data = useChartAssignmentsData()
const scroller = useSampleScroller()

const plot = ref({})
const showSpinner = ref(false)

const scale = ref({
  mode: 'average',
  max: null,
  log: true
})
const sumOffered = useSumOffered(scale, () => app.data.sample.list, 'intensity_sum')

const drawMode = ref('markers')

const chartTitle = computed(() => {
  const batchName = app.data.batch?.focused?.sample_batch_name || null
  const sampleCount = app.data.sample?.list.length || 0
  if (!batchName) return ''
  return `<i>Batch:</i>\t<b> ${batchName} </b>\t<i>(${sampleCount} samples)</i>`
})

// The chart's status line. It carries a failed series load as well as the
// count, because the store now asks the API to keep quiet about these requests
// - a chunk cancelled when the selection moves on is not a failure worth a
// toast - and a chart that just came up empty owes the reader a reason.
const chartSubtitle = computed(() => {
  if (data.error) return `<i>Could not load the selected batch peaks:</i> ${data.error}`
  const ticked = data.drawnSelectedCount
  const open = data.openDrawnUnticked
  if (!ticked && !open) {
    if (data.pending) return '<i>Assignments:</i>\t\t loading'
    return 'Select batch peaks in the Batch peaks ledger to plot their time series'
  }
  if (!ticked) return '<i>Assignments:</i>\t\t the open batch peak'
  const andOpen = open ? ' and the open one' : ''
  // The ledger caps its own selection, so the two counts normally agree; when
  // they do not, saying only the plotted one would claim the chart shows a
  // selection it is showing the head of.
  if (data.truncated) {
    const total = data.selectedCount.toLocaleString('en-US')
    return `<i>Assignments:</i>\t\t ${ticked} of ${total} selected batch peaks${andOpen}`
  }
  return `<i>Assignments:</i>\t\t ${ticked} selected batch peak${ticked === 1 ? '' : 's'}${andOpen}`
})

// What the points are a reading of: the batch peak's intensity, times the
// sample's length in "sum" mode. The backend names each sample's unit for both.
const quantity = computed(() => (scale.value.mode == 'average' ? 'intensity' : 'intensity_sum'))
// The axis names a unit only when every sample shares it
const unit = computed(() => sharedUnit(app.data.sample.list, quantity.value))

/**
 * Scale traces based on average/sum mode (shallow copies; store arrays untouched).
 */
const traces = computed(() => {
  if (!data.traces.length) return []

  const sampleList = app.data.sample.list
  const average = scale.value.mode == 'average'
  const customdata = sampleList.map((sample) => [
    sample.datetime,
    sampleUnit(sample, quantity.value) ?? ''
  ])

  return data.traces.map((trace) => ({
    ...toRaw(trace),
    mode: drawMode.value,
    // The store colors traces via marker.color only; without an explicit line
    // color plotly would pick unrelated colorway colors for the line segments.
    // Tier lives on marker.symbol, so lines+markers keeps the tier encoding.
    // The open batch peak's line is heavier, as its markers are larger.
    ...(drawMode.value !== 'markers'
      ? { line: { color: trace.marker.color, width: trace.assignmentData?.open ? 3 : 1 } }
      : {}),
    customdata,
    y: average
      ? trace.y
      : trace.y.map((value, i) => (value !== null ? value * sampleList[i].length : null))
  }))
})

const xAxis = computed(() => ({
  tickformat: data.xField?.field === 'time_of_day' ? '%H:%M:%S' : undefined
}))

const dragmode = ref('zoom')
const zoom = { rangeX: null, rangeY: null }

// The window of the scope strip, on this chart's x axis (lib/scope): the x
// range the chart is drawn at in place of an autorange, kept as its data
// reloads. A new window drops the user's own x zoom so it shows.
const windowRange = useWindowRange(() => data.xField?.field, {
  onChange: () => {
    zoom.rangeX = null
  }
})

// Back to the whole view: the window, or the whole data with none.
const resetView = () =>
  plot.value?.resetZoom(windowRange.value ? { xRange: windowRange.value } : {})

// The cursor: a line at the focused sample, where the traces draw it. The
// traces carry one point per sample of the list, on one x axis, so its x is
// the first trace's at the sample's place. None while no sample is focused,
// or the focused one is not in the list (its place -1, which holds no x).
const cursorX = computed(() => {
  const focusedId = app.data.sample.focusedId
  const index = app.data.sample.list.findIndex((sample) => sample.sample_item_id === focusedId)
  return data.traces[0]?.x?.[index] ?? null
})
const cursorShapes = computed(() =>
  cursorX.value == null
    ? []
    : [
        {
          type: 'line',
          xref: 'x',
          yref: 'paper',
          x0: cursorX.value,
          x1: cursorX.value,
          y0: 0,
          y1: 1,
          line: { color: ink.value.focusedPeak, width: 1.5, dash: 'dot' },
          layer: 'below'
        }
      ]
)

const layout = computed(() => {
  const scaleRangeY =
    scale.value.max && scale.value.max > 0
      ? { range: [0, scale.value.max], autorange: false }
      : null

  const autorange = { range: null, autorange: true }
  const yRange = scaleRangeY
    ? { ...scaleRangeY, autorange: false }
    : zoom.rangeY
      ? { ...zoom.rangeY, autorange: false }
      : autorange
  // Read first, whatever the zoom: a new window has to rebuild the layout
  // even while the user's zoom stands, so that the zoom it drops goes too.
  const brushed = windowRange.value
  const xRange = zoom.rangeX
    ? { ...zoom.rangeX, autorange: false }
    : brushed
      ? { range: brushed, autorange: false }
      : autorange

  return {
    xaxis: {
      title: { text: data.xField?.label },
      autorange: true,
      automargin: true,
      showgrid: true,
      gridcolor: ink.value.grid,
      tickmode: 'array',
      tickangle: 45,
      gridwidth: 1,
      ...xAxis.value,
      ...xRange
    },
    yaxis: {
      title: { text: axisTitle('Intensity', unit.value) },
      type: scale.value.log ? 'log' : 'lin',
      showgrid: true,
      gridcolor: ink.value.grid,
      rangemode: 'tozero',
      gridwidth: 1,
      ...yRange
    },
    margin: { l: 50, r: 50, t: 50, b: 50 },
    showlegend: true,
    autosize: true,
    dragmode: dragmode.value,
    shapes: cursorShapes.value
  }
})

/**
 * Click a point -> focus its sample, then the sample peak the point was folded
 * from: the spectrum above shows it, and the cursor moves to it. The ledger
 * stays on Whole batch, where this chart is drawn (PaneDetail.vue), so the
 * chart stays too (`show: false`); This sample is one click away in the
 * ledger's header. The shared `focusSamplePeak` is where the wait for the peak
 * store and the string comparison of ids live. A click on the TIC trace, or on a sample where this
 * batch peak was never observed, focuses the sample and stops there -- this
 * handler writes no peak focus in that case. What the peak focus then does is
 * the general rule for any sample switch: it follows the peak that was already
 * focused into the new sample (see `peakFocusFollow`). That follow stands down
 * whenever a peak is focused here, so an explicit click-through always wins
 * over it.
 */
async function onClick({ pointIndex, curveNumber }) {
  if (pointIndex == null) return
  const sample = app.data.sample.list[pointIndex]
  if (!sample) {
    app.data.sample.unfocus()
    return
  }
  await focusSamplePeak(app, sample, data.samplePeakIdAt(curveNumber, pointIndex), {
    show: false
  })
}

/** Box/lasso select -> update sample selection. */
function onSelect({ points }) {
  const samples = points.map((i) => app.data.sample.list[i])
  app.data.sample.selected = samples
  scroller.scrollToSamples(app.data.sample.selectedIds)
}

// Selected samples, drawn with the traces so a reload redraws them selected
const selectedPoints = useSelectedSamplePoints(app)

let loadingTimeout = null

watch(
  () => data.resetChart,
  () => {
    if (plot.value) {
      zoom.rangeX = null
      zoom.rangeY = null
      resetView()
    }
  }
)

watch(
  () => data.pending,
  (isLoading) => {
    if (loadingTimeout) {
      clearTimeout(loadingTimeout)
      loadingTimeout = null
    }
    if (isLoading) {
      loadingTimeout = setTimeout(() => {
        showSpinner.value = true
      }, 1000)
    } else {
      showSpinner.value = false
    }
  },
  { immediate: true }
)

watch(
  () => scale.value.log,
  (prev, next) => {
    if (next) {
      scale.value.max = null
      resetView()
    }
  }
)

onUnmounted(() => {
  if (loadingTimeout) clearTimeout(loadingTimeout)
})
</script>

<template>
  <figure
    style="height: 100%; position: relative"
    v-help.top="{
      message: `
        <h1>Batch Assignments</h1>
        <p>
        Time series of the batch peaks selected in the Batch peaks ledger: one
        trace per batch peak, one point per sample. The batch peak whose card
        is open is drawn too, ticked or not, with larger markers and its name
        in bold. Marker fill encodes the
        consensus tier &mdash; filled squares assigned, open squares
        candidate, open diamonds below assignability, open circles unassigned
        &mdash; and an open x marks a reagent or artifact peak. The neutral
        open-diamond trace is the total ion current (TIC) reference. The
        dotted line marks the focused sample. Click a point to focus its
        sample and the peak the point was measured from, which the spectrum
        above then shows. Drag with the select tool to select samples instead.
        </p>`,
      doc: app.ui.help.docUrl('how-it-works/peak-assignment/#batch-peaks')
    }"
  >
    <div v-if="showSpinner" class="loading-indicator">
      <ProgressSpinner strokeWidth="3px" />
    </div>

    <BaseChartPlotly
      id="ChartBatchAssignments"
      ref="plot"
      :title="chartTitle"
      :subtitle="chartSubtitle"
      :data="traces"
      :selectedPoints="selectedPoints"
      :layout="layout"
      @click="onClick"
      @dragmode="
        (mode) => {
          dragmode = mode
        }
      "
      @select="onSelect"
      @zoom="
        ({ rangeX, rangeY }) => {
          zoom.rangeX = rangeX ?? zoom.rangeX
          zoom.rangeY = rangeY ?? zoom.rangeY
        }
      "
    >
      <template v-slot:settings>
        <ToolbarIntensityScale v-model="scale" :sumOffered="sumOffered" />
        <div style="height: 0.5rem" />
        <ToolbarDrawMode v-model="drawMode" />
        <div style="height: 0.5rem" />
        <FloatLabel>
          <Select
            v-model="data.xField"
            :options="data.xFields"
            optionLabel="label"
            dataKey="field"
            filter
            fluid
          />
          <label>X-axis</label>
        </FloatLabel>
      </template>
    </BaseChartPlotly>
  </figure>
</template>

<style scoped>
.loading-indicator {
  position: absolute;
  top: 10px;
  left: 50px;
  z-index: 1000;
  background-color: transparent;
  border-radius: 4px;
  padding: 8px;
}

.loading-indicator :deep(.p-progressspinner) {
  width: 20px !important;
  height: 20px !important;
}
</style>
