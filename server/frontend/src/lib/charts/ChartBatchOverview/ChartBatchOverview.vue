<script setup>
import { ref, computed, watch, toRaw, onUnmounted } from 'vue'

import Button from 'primevue/button'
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
import { useSampleScroller } from '@/lib/panes/PaneBrowserSample/stores'
import { useCollectionTable } from '@/lib/panes/PaneBrowserMatch/stores/collectionTable'
import { useChartData } from './data'

const app = useApp()
// The chart colours of the theme in use.
const ink = computed(() => chartInk(app.ui.darkmode.active))
const data = useChartData()
const scroller = useSampleScroller()
const collectionTable = useCollectionTable()

const plot = ref({})
const showSpinner = ref(false)

const scale = ref({
  mode: 'average',
  max: null,
  log: true
})
const sumOffered = useSumOffered(scale, () => app.data.sample.list, 'intensity_sum')

// Trace draw style; the options live in ToolbarDrawMode, shared with the
// assignments chart so the two sides of the switch offer the same control.
const drawMode = ref('markers')

// The title says only what the top bar's breadcrumb does not: how many samples
// the chart spans, and under it how many ions it draws. The batch and the
// target collection are the breadcrumb's; the unit is the y axis's. Without a
// collection the second line names what is drawn, so the title keeps its two
// lines and the plot its place as one opens.
const chartTitle = computed(() => {
  if (!app.data.batch?.focused) return ''
  const samples = app.data.sample?.list.length || 0
  return `${samples} sample${samples === 1 ? '' : 's'}`
})

const chartSubtitle = computed(() => {
  if (!app.data.batch?.focused) return null
  if (!app.data.match.collection.focused) return '<i>TIC only</i>'
  const ions = app.data.match.ion.selected.length
  return `<i>${ions} selected ion${ions === 1 ? '' : 's'}</i>`
})

// Without a target collection the chart draws the TIC alone, and a line above
// it says how to add the matches, with a button that goes to the collections.
// A batch with no samples has nothing to match yet, so nothing to ask for.
// Nor is there before the first load of the collections has ended: the page's
// link may open one. Later loads keep the line, as each click on a sample is one.
const collectionsLoaded = computed(
  (loaded) =>
    Boolean(loaded) ||
    (Boolean(app.data.batch?.focused) &&
      (!app.data.match.collection.pending || app.data.match.collection.list.length > 0))
)
const promptForCollection = computed(
  () =>
    collectionsLoaded.value &&
    Boolean(app.data.batch?.focused) &&
    !app.data.match.collection.focused &&
    (app.data.sample?.list?.length ?? 0) > 0
)

// The PNG export's file name names what the title leaves to the breadcrumb:
// the batch, and the target collection when one is open, so charts saved from
// several batches can be told apart. BaseChartPlotly merges `config` shallowly,
// so the export's options go whole.
const exportConfig = computed(() => {
  const names = [
    app.data.batch?.focused?.sample_batch_name,
    app.data.match.collection.focused?.target_collection_name
  ].filter(Boolean)
  const filename = names
    .join(' ')
    .toLowerCase()
    .replaceAll(/[\\/:*?"<>|]/g, '')
    .trim()
    .replaceAll(/[\s-]+/g, '_')
  return {
    toImageButtonOptions: { format: 'png', filename, height: 500, width: 700, scale: 1 }
  }
})

// What the points are a reading of: the match's intensity, times the sample's
// length in "sum" mode. The backend names each sample's unit for both.
const quantity = computed(() => (scale.value.mode == 'average' ? 'intensity' : 'intensity_sum'))
// The axis names a unit only when every sample shares it
const unit = computed(() => sharedUnit(app.data.sample.list, quantity.value))

/**
 * Scale traces based on average/sum mode.
 * Builds shallow trace copies with new y/customdata where the mode changes
 * them — no deep clone: the store's arrays are never mutated here, and the
 * unit-bearing customdata is computed once and shared across all traces.
 */
const traces = computed(() => {
  if (!data.traces.length) return []

  const sampleList = app.data.sample.list
  const average = scale.value.mode == 'average'
  // Unit lives in the second element of customdata; datetime in the first
  const customdata = sampleList.map((sample) => [
    sample.datetime,
    sampleUnit(sample, quantity.value) ?? ''
  ])

  return data.traces.map((trace) => ({
    ...toRaw(trace),
    mode: drawMode.value,
    // The store colors traces via marker.color only; without an explicit line
    // color plotly would pick unrelated colorway colors for the line segments
    ...(drawMode.value !== 'markers' ? { line: { color: trace.marker.color, width: 1 } } : {}),
    customdata,
    // In "sum" mode multiply each intensity by its sample's length in seconds
    y: average
      ? trace.y
      : trace.y.map((value, i) => (value !== null ? value * sampleList[i].length : null))
  }))
})

const xAxis = computed(() => ({
  // Do not display dummy date for 'Time of day' x-axis, default for others
  tickformat: data.xField?.field === 'time_of_day' ? '%H:%M:%S' : undefined,
  // A shared acquisition metadata field names its axis: linear for a number,
  // date for a datetime, categories for the rest. Plotly guesses the others.
  type: data.xField?.axis ?? '-'
}))

const dragmode = ref('zoom')

const zoom = {
  rangeX: null,
  rangeY: null
}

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
    dragmode: dragmode.value
  }
})

/**
 * Handle click on chart point - focus sample and ion directly
 */
async function onClick({ pointIndex, curveNumber }) {
  if (pointIndex == null || curveNumber == null) return

  await app.data.match.visualized.clear()

  const sample = app.data.sample.list[pointIndex]

  // Focus sample corresponding to the clicked data point
  if (sample) {
    app.data.sample.focus(sample)
    // Scroll to sample in table
    scroller.scrollToSample(app.data.sample.focusedId)
  } else {
    app.data.sample.unfocus()
  }

  // Focus on the corresponding ion using the trace index
  const trace = data.traces[curveNumber]
  if (!trace?.matchData) return

  const { target_ion_id } = trace.matchData

  app.ui.tab.active = 'match'
  await app.data.match.visualized.set({
    sampleId: sample.sample_item_id,
    ionId: target_ion_id,
    collectionId: app.data.match.collection.focusedId
  })
}

/**
 * Handle selection on chart - update sample selection
 */
function onSelect({ points }) {
  const samples = points.map((i) => app.data.sample.list[i])
  app.data.sample.selected = samples
  // Scroll to first selected sample in table
  scroller.scrollToSamples(app.data.sample.selectedIds)
}

// Selected samples, drawn with the traces so a reload redraws them selected
const selectedPoints = useSelectedSamplePoints(app)

let loadingTimeout = null

// Watch for chart reset trigger from data store
watch(
  () => data.resetChart,
  () => {
    if (plot.value) {
      // Reset zoom state
      zoom.rangeX = null
      zoom.rangeY = null
      // Reset chart zoom to autorange
      resetView()
    }
  }
)

// Watch loading state for loading spinner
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
    // Clear y-axis zoom when switching to log scale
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
  <figure style="height: 100%; position: relative">
    <div v-if="showSpinner" class="loading-indicator">
      <ProgressSpinner strokeWidth="3px" />
    </div>

    <div v-if="promptForCollection" class="collection-prompt" data-testid="collection-prompt">
      <span>Select a target collection to add its matches to the chart.</span>
      <Button
        label="Go to target collections"
        icon="pi ph ph-crosshair"
        size="small"
        severity="secondary"
        @click="collectionTable.focusTable()"
      />
    </div>

    <BaseChartPlotly
      class="chart"
      id="ChartBatchOverview"
      ref="plot"
      :title="chartTitle"
      :subtitle="chartSubtitle"
      :data="traces"
      :selectedPoints="selectedPoints"
      :layout="layout"
      :config="exportConfig"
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
/* The prompt takes its own height and the chart what is left. */
figure {
  display: flex;
  flex-direction: column;
}

.chart {
  flex: 1 1 0;
}

.collection-prompt {
  flex: 0 0 auto;
  display: flex;
  flex-flow: row wrap;
  align-items: center;
  justify-content: center;
  gap: var(--space-2);
  padding: var(--space-2);
}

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
