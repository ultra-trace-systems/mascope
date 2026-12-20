import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { useApp } from '@/stores'

import { api } from '@/api'

import { traceIsotopeColour } from '../matchTraces.js'

export const useChartData = defineStore('chart.match.spectra', () => {
  const traces = ref([])
  const length = ref()
  const unit = ref('')

  const app = useApp()

  // Each isotope's profile trace by its id, the trace its colour is read off.
  const profiles = new Map()

  /**
   * Give each visualized isotope its profile's colour in the theme in use, the
   * one the chart draws it in: the rating dialog writes the isotope's m/z in it.
   * A profile without an isotope index keeps the colour it came with.
   */
  function paintIsotopes() {
    for (const isotope of app.data.match.visualized.isotopes ?? []) {
      const trace = profiles.get(isotope.target_isotope_id)
      if (!trace) continue
      isotope.color = traceIsotopeColour(trace, app.ui.darkmode.active) ?? trace.line.color
    }
  }

  // A theme switch recolours the isotopes, without a reload.
  watch(() => app.ui.darkmode.active, paintIsotopes)

  app.ui.chart.register({
    name: 'ChartMatchSpectra',
    clear: () => {
      traces.value = []
      length.value = 0
      profiles.clear()
      // The next visualization's traces bring their own unit
      unit.value = ''
    }
  })

  api.socket.on('visualization_signal_sum_spectrum', ({ sid, data }) => {
    // Ignore if SID does not match (user has multiple sessions open)
    if (sid !== api.socket.id) return
    for (let trace of data) {
      length.value = length.value + trace.x.length
      unit.value = trace.unit ? trace.unit : unit.value
      trace.x = new Float32Array(trace.x)
      trace.y = new Float32Array(trace.y)

      // Check if the trace has target_isotope_id and update the corresponding isotope in activeIsotopes
      if (trace.target_isotope_id) {
        // The isotope's measured profile: dotted at its samples once zoomed in
        // on them.
        trace.markSamples = true
        profiles.set(trace.target_isotope_id, trace)
      }
    }
    paintIsotopes()
    traces.value = [...traces.value, ...data]
  })
  return { traces, length, unit }
})
