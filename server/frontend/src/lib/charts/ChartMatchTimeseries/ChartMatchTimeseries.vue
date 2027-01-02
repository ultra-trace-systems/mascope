<script setup>
import { ref, computed, toRaw, watch, onMounted } from 'vue'

import { useApp } from '@/stores'

import BaseChartPlotly from '../BaseChartPlotly.vue'
import { chartInk } from '../colors.js'
import { themedTrace } from '../matchTraces.js'
import { useChartData } from './data.js'
import { ToolbarIntensityScale } from '@/lib/toolbars'
import { axisTitle } from '@/lib/intensityUnits'

const app = useApp()
// The chart colours of the theme in use.
const ink = computed(() => chartInk(app.ui.darkmode.active))
const data = useChartData()

const scale = defineModel()

defineProps({
  // Whether the Match tab's charts, which share this chart's scale switch,
  // offer the Sum mode
  sumOffered: {
    type: Boolean,
    required: true
  }
})

const plot = ref(null)

const sampleLength = computed(() =>
  // Length of the selected sample in seconds
  app.data.sample.selected.length != 1 ? null : app.data.sample.selected[0].length
)

const traces = computed(() => {
  if (plot.value === null) return []
  // Scale trace y-values based on "sum / average" toggle
  if (sampleLength.value === null) {
    return []
  }
  // Each isotope in its theme's colour, the one it has in the spectra: a theme
  // switch recolours them here, without a reload.
  const themed = data.traces.map((trace) => themedTrace(trace, app.ui.darkmode.active))
  return scale.value.mode == 'average'
    ? // Shallow copy: only the fill mode changes, the (potentially long,
      // one point per scan) data arrays can be shared with the store
      themed.map((trace) => ({ ...toRaw(trace), fill: 'none' }))
    : themed.toReversed()
})

watch(
  () => app.data.match.visualized.isotopes,
  () => {
    // Reset zoom when data changes
    if (plot.value !== null) {
      plot.value.resetZoom()
    }
  }
)

onMounted(() => {
  scale.value.log = true
})

// The chart fills its parent, and the layout names no height of its own: a
// Plotly resize deletes a layout height and autosizes to the container. It
// follows the splitter, and takes its size when the Match tab shows, by
// BaseChartPlotly's observer of its container.

const layout = computed(() => ({
  xaxis: {
    title: { text: 'Time [s]' },
    autorange: true,
    showgrid: true,
    gridcolor: ink.value.grid,
    gridwidth: 1
  },
  yaxis: {
    // The unit the traces are served in: a height on an Orbitrap, an area on
    // a TOF
    title: { text: axisTitle('Peak intensity', data.unit) },
    showgrid: true,
    autorange: true,
    rangemode: 'tozero',
    type: scale.value.log ? 'log' : 'lin',
    gridcolor: ink.value.grid,
    gridwidth: 1
  },
  margin: { l: 50, r: 30, t: 30, b: 40 },
  dragmode: 'zoom',
  showlegend: true,
  legend: {
    x: 1,
    y: 1
  }
}))
</script>

<template>
  <figure
    v-if="app.data.match.visualized.isotopes?.length"
    style="
      padding: 0;
      margin: 0;
      width: 100%;
      height: 100%;
      min-width: 0;
      overflow: hidden;
      flex-shrink: 1;
    "
  >
    <div style="width: 100%; height: 100%; min-width: 0; overflow: hidden">
      <BaseChartPlotly
        id="ChartMatchTimeseries"
        ref="plot"
        title="Timeseries"
        :data="traces"
        :layout="layout"
      >
        <template v-slot:settings>
          <ToolbarIntensityScale v-model="scale" :sumOffered="sumOffered" />
        </template>
      </BaseChartPlotly>
    </div>
  </figure>
</template>
