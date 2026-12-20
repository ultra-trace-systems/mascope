import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// The match tab's two charts keep the unit their traces were served in, and
// drop it when the charts are cleared, so the next visualization - of another
// sample, maybe of another instrument - names only the unit it brings.

const handlers = vi.hoisted(() => ({ socket: {}, clear: {} }))
vi.mock('@/api', () => ({
  api: {
    socket: {
      id: 'sid-1',
      on: (event, handler) => (handlers.socket[event] = handler)
    }
  }
}))
vi.mock('@/stores', () => ({
  useApp: () => ({
    ui: {
      chart: { register: ({ name, clear }) => (handlers.clear[name] = clear) },
      darkmode: { active: false }
    },
    data: { match: { visualized: { isotopes: [] } } }
  })
}))

const { useChartData: useTimeseries } = await import('@/lib/charts/ChartMatchTimeseries/data.js')
const { useChartData: useSpectra } = await import('@/lib/charts/ChartMatchSpectra/data.js')

const trace = (unit) => ({ name: 't', x: [1, 2], y: [3, 4], unit })

describe.each([
  ['ChartMatchTimeseries', useTimeseries, 'visualization_signal_timeseries'],
  ['ChartMatchSpectra', useSpectra, 'visualization_signal_sum_spectrum']
])('%s data store unit', (name, useStore, event) => {
  beforeEach(() => setActivePinia(createPinia()))

  it('keeps the unit its traces were served in', () => {
    const store = useStore()
    handlers.socket[event]({ sid: 'sid-1', data: [trace('ions/s·ns')] })
    expect(store.unit).toBe('ions/s·ns')
  })

  it('drops the unit when the chart is cleared', () => {
    const store = useStore()
    handlers.socket[event]({ sid: 'sid-1', data: [trace('counts')] })
    handlers.clear[name]()
    expect(store.unit).toBe('')
  })
})
