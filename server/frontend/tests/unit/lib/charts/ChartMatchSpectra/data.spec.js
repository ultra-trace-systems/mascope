import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The spectra store gives each visualized isotope its colour, which the rating
// dialog writes the isotope's m/z in. It is the colour the chart draws the
// isotope's profile in: its theme's list at the isotope's index, recoloured on a
// theme switch (#3874).

const { app, socket } = vi.hoisted(() => ({ app: {}, socket: { id: 'me', handlers: {} } }))

vi.mock('@/stores', async () => {
  const { reactive } = await import('vue')
  Object.assign(
    app,
    reactive({
      data: { match: { visualized: { isotopes: null } } },
      ui: { darkmode: { active: false }, chart: { registered: [], register: () => {} } }
    })
  )
  app.ui.chart.register = (chart) => app.ui.chart.registered.push(chart)
  return { useApp: () => app }
})

vi.mock('@/api', () => ({
  api: {
    socket: {
      get id() {
        return socket.id
      },
      on: (event, handler) => {
        socket.handlers[event] = handler
      }
    }
  }
}))

const { glasbey } = await import('@/lib/charts/colors.js')
const { useChartData } = await import('@/lib/charts/ChartMatchSpectra/data.js')

/** An isotope's profile trace as the backend streams it, its arrays as bytes. */
const profile = (isotopeId, index, { key = true } = {}) => ({
  name: isotopeId,
  target_isotope_id: isotopeId,
  ...(key ? { isotope_index: index } : {}),
  line: { color: 'rgb(1,2,3)' },
  fillcolor: 'rgba(1,2,3, .3)',
  x: new Float32Array([1, 2]).buffer,
  y: new Float32Array([3, 4]).buffer
})

const stream = (data) => socket.handlers.visualization_signal_sum_spectrum({ sid: 'me', data })

let store

beforeEach(() => {
  setActivePinia(createPinia())
  app.ui.darkmode.active = false
  app.ui.chart.registered = []
  app.data.match.visualized.isotopes = [
    { target_isotope_id: 'm0', color: null },
    { target_isotope_id: 'm1', color: null }
  ]
  store = useChartData()
})

// Each case's store stops watching the theme with it, so no earlier store
// paints this case's isotopes.
afterEach(() => store.$dispose())

const colours = () => app.data.match.visualized.isotopes.map((isotope) => isotope.color)

describe('ChartMatchSpectra isotope colours', () => {
  it.each(['light', 'dark'])("gives each isotope the %s theme's colour by its index", (theme) => {
    app.ui.darkmode.active = theme === 'dark'
    stream([profile('m0', 0), profile('m1', 1)])

    expect(colours()).toEqual(glasbey[theme].slice(0, 2))
    expect(store.traces).toHaveLength(2)
  })

  it('recolours the isotopes when the theme changes', async () => {
    stream([profile('m0', 0), profile('m1', 1)])
    expect(colours()).toEqual(glasbey.light.slice(0, 2))

    app.ui.darkmode.active = true
    await nextTick()
    expect(colours()).toEqual(glasbey.dark.slice(0, 2))
  })

  it('gives an isotope streamed later its colour too', () => {
    stream([profile('m0', 0)])
    stream([profile('m1', 1)])

    expect(colours()).toEqual(glasbey.light.slice(0, 2))
  })

  it('keeps the colour a trace without the key came with', () => {
    app.ui.darkmode.active = true
    stream([profile('m0', 0, { key: false })])

    expect(colours()).toEqual(['rgb(1,2,3)', null])
  })

  it('forgets the profiles when the chart is cleared', async () => {
    stream([profile('m0', 0)])
    const [chart] = app.ui.chart.registered
    chart.clear()
    app.data.match.visualized.isotopes = [{ target_isotope_id: 'm0', color: 'kept' }]

    app.ui.darkmode.active = true
    await nextTick()
    expect(colours()).toEqual(['kept'])
    expect(store.traces).toEqual([])
  })

  it("ignores another session's stream", () => {
    socket.handlers.visualization_signal_sum_spectrum({ sid: 'other', data: [profile('m0', 0)] })

    expect(colours()).toEqual([null, null])
  })
})
