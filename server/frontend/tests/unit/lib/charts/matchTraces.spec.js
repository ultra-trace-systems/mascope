import { describe, it, expect } from 'vitest'
import { reactive } from 'vue'

import { glasbey, ink } from '@/lib/charts/colors.js'
import { themedTrace, traceIsotopeColour } from '@/lib/charts/matchTraces.js'

// The backend colours each isotope's traces from one list for both themes and
// sends the matched peak white, so the match charts recolour both by theme
// (#3874). The traces here are shaped as the backend sends them.

/** An isotope's profile in the spectrum, as the backend sends it. */
const profile = (index, extra = {}) => ({
  name: '159',
  target_isotope_id: `isotope-${index}`,
  isotope_index: index,
  type: 'scatter',
  mode: 'lines',
  line: { color: 'rgb(1,2,3)' },
  fill: 'tozeroy',
  fillcolor: 'rgba(1,2,3, .3)',
  x: new Float32Array([1, 2]),
  y: new Float32Array([3, 4]),
  ...extra
})

/** The same isotope's time series, as the backend sends it. */
const timeseries = (index) => ({
  name: '158.973520',
  isotope_index: index,
  type: 'scatter',
  mode: 'lines',
  line: { color: 'rgb(1,2,3)' },
  fill: 'tozeroy',
  fillcolor: 'rgba(1,2,3,.3)',
  x: new Float32Array([0, 1]),
  y: new Float32Array([5, 6])
})

const highlight = () => ({
  name: '158.973520',
  type: 'scatter',
  mode: 'lines+markers',
  line: { color: 'white' },
  matched_peak: true,
  x: [158.97, 158.97],
  y: [0, 10]
})

describe.each(['light', 'dark'])('themedTrace on the %s theme', (theme) => {
  const dark = theme === 'dark'

  it("colours each isotope's line from the theme's list, by its index", () => {
    const colours = [0, 1, 2].map((index) => themedTrace(profile(index), dark).line.color)
    expect(colours).toEqual(glasbey[theme].slice(0, 3))
  })

  it('keeps the fill at the opacity the backend sends, 0.3', () => {
    const drawn = themedTrace(profile(1), dark)
    expect(drawn.fillcolor).toBe(`${glasbey[theme][1]}4d`)
    expect(parseInt(drawn.fillcolor.slice(7), 16) / 255).toBeCloseTo(0.3, 2)
  })

  it('gives an isotope the same colour in the spectrum and the time series', () => {
    for (const index of [0, 1, 7]) {
      const spectrum = themedTrace(profile(index), dark)
      const series = themedTrace(timeseries(index), dark)
      expect(series.line.color).toBe(spectrum.line.color)
      expect(series.fillcolor).toBe(spectrum.fillcolor)
    }
  })

  it("wraps an index past the list's end", () => {
    const length = glasbey[theme].length
    expect(themedTrace(profile(length + 1), dark).line.color).toBe(glasbey[theme][1])
  })

  it("draws the matched peak in the theme's colour", () => {
    expect(themedTrace(highlight(), dark).line.color).toBe(ink[theme].matchedPeak)
  })

  it('draws a trace with neither key as it came', () => {
    const { isotope_index: _index, ...plain } = profile(0)
    expect(themedTrace(plain, dark)).toBe(plain)
    const { matched_peak: _flag, ...white } = highlight()
    expect(themedTrace(white, dark)).toBe(white)
  })
})

describe('themedTrace', () => {
  it('recolours an isotope when the theme changes', () => {
    expect(themedTrace(profile(0), true).line.color).not.toBe(
      themedTrace(profile(0), false).line.color
    )
  })

  it("leaves the store's trace as it was and shares its data arrays", () => {
    const source = profile(0)
    const trace = reactive(source)
    const drawn = themedTrace(trace, false)
    expect(trace.line.color).toBe('rgb(1,2,3)')
    expect(trace.fillcolor).toBe('rgba(1,2,3, .3)')
    expect(drawn.x).toBe(source.x)
    expect(drawn.y).toBe(source.y)
    expect(drawn.target_isotope_id).toBe('isotope-0')
  })

  it('leaves a trace with no fill without one', () => {
    const { fill: _fill, fillcolor: _fillcolor, ...line } = profile(2)
    expect(themedTrace(line, false)).not.toHaveProperty('fillcolor')
  })
})

describe('traceIsotopeColour', () => {
  it('is null for a trace with no isotope index', () => {
    expect(traceIsotopeColour({ line: { color: 'rgb(1,2,3)' } }, false)).toBeNull()
    expect(traceIsotopeColour(undefined, false)).toBeNull()
  })

  it('reads index 0 as an index', () => {
    expect(traceIsotopeColour({ isotope_index: 0 }, true)).toBe(glasbey.dark[0])
  })
})
