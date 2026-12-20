import { ref } from 'vue'
import { defineStore } from 'pinia'

import { useApp } from '@/stores'
import { api } from '@/api'

export const useChartData = defineStore('chart.match.timeseries', () => {
  const traces = ref([])
  const length = ref()
  const unit = ref('')

  const app = useApp()

  app.ui.chart.register({
    name: 'ChartMatchTimeseries',
    clear: () => {
      traces.value = []
      length.value = 0
      // The next visualization's traces bring their own unit
      unit.value = ''
    }
  })

  api.socket.on('visualization_signal_timeseries', ({ sid, data }) => {
    // Ignore if SID does not match (user has multiple sessions open)
    if (sid !== api.socket.id) return
    for (let trace of data) {
      length.value = trace.x.length
      unit.value = trace.unit ? trace.unit : unit.value
      trace.x = new Float32Array(trace.x)
      trace.y = new Float32Array(trace.y)
    }
    traces.value = [...traces.value, ...data]
  })
  return { traces, length, unit }
})
