<script setup>
// The Figure renderer: one component that draws a Figure spec, the visual
// digests' versioned JSON document of eight primitives
// (libraries/viz/src/mascope_viz/charts/spec.py), with plotly.js through
// BaseChartPlotly. Explore, the dashboards and the AI panel draw with it
// (docs/dev/time_scopes.md, section 4.5).
//
// The mapping is figureSpec.js, which draws a spec as the package's plotly
// renderer does, so a spec reads the same here as in `dashboard.html`; the
// theme is the app's (colors.js, figureTheme), so it reads as one system with
// the hand-written charts beside it, in both colour schemes.
import { computed } from 'vue'

import { useApp } from '@/stores'

import BaseChartPlotly from './BaseChartPlotly.vue'
import { figureTheme } from './colors.js'
import { FACET_MODES, drawFigure, faceted, readFigure } from './figureSpec.js'

const app = useApp()

const props = defineProps({
  id: {
    type: String,
    required: true
  },
  // The Figure spec, as its JSON document (`Figure.to_dict`; what the figure
  // route answers in `data.figure`).
  spec: {
    type: Object,
    required: true
  },
  // How the series of one compound under several adducts are laid out: one
  // panel with a trace per adduct (`overlay`), a panel per adduct (`split`),
  // or the adduct `facet` alone (`one`). The host view sets it from its
  // facet control (time_scopes.md, 4.2).
  facets: {
    type: String,
    default: 'overlay',
    validator: (mode) => FACET_MODES.includes(mode)
  },
  // The adduct `one` keeps, as the figure's summary names it; the first
  // without one.
  facet: {
    type: String,
    default: null
  },
  // The renderer's height, as CSS; without one, the height the package
  // would draw the figure at. The chart fills it (BaseChartPlotly: a chart is
  // sized by its container, never by its layout).
  height: {
    type: String,
    default: null
  },
  loading: {
    type: Boolean,
    default: false
  }
})

// `point`: a click on a series' point, with the series' key and the time as
// an ISO 8601 instant, so the host can focus the sample there. A chart whose
// x is not a time (a diurnal profile's hour of day) emits nothing.
const emit = defineEmits(['point'])

// A document this app cannot read (a later spec version, not a spec at all)
// is said in place of the chart, not thrown into the view around it.
const read = computed(() => {
  try {
    return { figure: readFigure(props.spec), error: null }
  } catch (error) {
    return { figure: null, error: error.message }
  }
})

const drawn = computed(() => {
  const { figure } = read.value
  if (!figure) return null
  const laid = faceted(figure, { mode: props.facets, facet: props.facet })
  return drawFigure(laid, figureTheme(app.ui.darkmode.active))
})

const boxHeight = computed(() => props.height ?? (drawn.value ? `${drawn.value.height}px` : null))

/** A click on a series' point carries its key and time (figureSpec.js, `series`). */
function onClick(event) {
  const said = event?.customdata
  if (!Array.isArray(said) || said.length !== 2) return
  const [key, time] = said
  if (key == null || time == null) return
  emit('point', key, time)
}
</script>

<template>
  <div class="figure-renderer" :style="{ height: boxHeight }">
    <p v-if="read.error" class="figure-error" role="alert">
      This figure cannot be drawn: {{ read.error }}
    </p>
    <BaseChartPlotly
      v-else
      :id="id"
      :title="drawn.title"
      :subtitle="drawn.subtitle"
      :data="drawn.data"
      :layout="drawn.layout"
      :loading="loading"
      @click="onClick"
    />
  </div>
</template>

<style scoped>
.figure-renderer {
  width: 100%;
  min-width: 0;
  min-height: 0;
}

.figure-error {
  color: var(--p-text-muted-color);
}
</style>
