import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick } from 'vue'

// BaseChartPlotly is stood in for by a component that keeps what it is handed
// and can be clicked as Plotly would click it; the app's dark mode is a flag a
// case flips.
vi.mock('@/lib/charts/BaseChartPlotly.vue', () => ({
  default: defineComponent({
    name: 'BaseChartPlotly',
    props: ['id', 'title', 'subtitle', 'data', 'layout', 'loading'],
    emits: ['click'],
    setup: () => () => h('div', { class: 'base-chart' })
  })
}))
vi.mock('@/stores', async () => {
  const { reactive } = await import('vue')
  const app = reactive({ ui: { darkmode: { active: false } } })
  return { useApp: () => app }
})

const { useApp } = await import('@/stores')
const { default: FigureRenderer } = await import('@/lib/charts/FigureRenderer.vue')
const { chartGrounds, figureThemes, ink } = await import('@/lib/charts/colors.js')
const { axisNames, drawFigure, faceted, facetValues, readFigure, rgba, token } =
  await import('@/lib/charts/figureSpec.js')
const { formatNumber, hoverTimes, parseTime } = await import('@/lib/charts/figureFrame.js')
const { followTimeTicks, timeTicks } = await import('@/lib/charts/timeTicks.js')
// The tick rule's cases, which the package's Python rule and its page copy
// (render/time_ticks.js) pass too: the rule is the package's, not the app's.
const { default: tickCases } =
  await import('../../../../../../libraries/viz/tests/fixtures/time_ticks.json')

// The package's fixture specs, each beside what its plotly renderer drew of
// it (libraries/viz/tests/fixtures/figure_contract.py writes them; the
// package's test_figure_contract.py keeps them current).
const documents = import.meta.glob('./figures/*.json', { import: 'default', eager: true })
const fixture = (name) => documents[`./figures/${name}.json`]
const contract = Object.entries(documents)
  .filter(([path]) => !path.endsWith('/theme.json'))
  .map(([path, document]) => [path.slice('./figures/'.length, -'.json'.length), document])

/** A number to six places, as the package's contract writes it; anything else as it is. */
const round = (value) =>
  typeof value === 'number' && !Number.isInteger(value)
    ? Math.round(value * 1e6) / 1e6
    : (value ?? null)

// The package writes a clear fill as rgba with no alpha; the app as
// `transparent`, since a chart names no colour outside colors.js.
const CLEAR = `rgba(${[0, 0, 0, 0]})`
const clear = (colour) => (colour === 'transparent' ? CLEAR : (colour ?? null))

/** What a drawing says of its traces, as the package's contract writes it. */
/** A trace's colours, as the package's contract writes them. */
const colourEntries = (trace) => {
  const marker = trace.marker ?? {}
  let colours = marker.color
  if (Array.isArray(colours)) {
    colours = [...new Set(colours.filter((c) => typeof c === 'string').map(clear))].sort()
  } else colours = typeof colours === 'string' ? clear(colours) : null
  const ends = trace.zmin !== undefined ? [trace.zmin, trace.zmax] : [marker.cmin, marker.cmax]
  const bar = trace.colorbar ?? marker.colorbar ?? {}
  return {
    line: trace.line?.color ?? null,
    marker: colours,
    scale: ends[0] === undefined ? null : ends.map(round),
    ticks: bar.ticktext ?? null
  }
}

const traceEntries = (data) =>
  data.map((trace) =>
    trace.type === 'table'
      ? { type: 'table', domain: { x: trace.domain.x.map(round), y: trace.domain.y.map(round) } }
      : {
          ...colourEntries(trace),
          type: trace.type,
          xaxis: trace.xaxis,
          yaxis: trace.yaxis,
          name: trace.name ?? null,
          showlegend: trace.showlegend ?? null,
          mode: trace.mode ?? null,
          fill: trace.fill ?? null,
          fillcolor: clear(trace.fillcolor),
          points: (trace.x ?? trace.y)?.length ?? null
        }
  )

const shapeEntries = (layout) =>
  layout.shapes.map((shape) => ({
    type: shape.type,
    xref: shape.xref,
    yref: shape.yref,
    x0: round(shape.x0),
    x1: round(shape.x1),
    y0: round(shape.y0),
    y1: round(shape.y1),
    fillcolor: shape.fillcolor ?? null,
    line: shape.line?.color ?? null,
    layer: shape.layer ?? null
  }))

const annotationEntries = (layout) =>
  layout.annotations.map((note) => ({
    text: note.text,
    xref: note.xref,
    yref: note.yref,
    x: round(note.x),
    y: round(note.y),
    xanchor: note.xanchor,
    yanchor: note.yanchor,
    yshift: round(note.yshift)
  }))

const axisEntries = (layout) =>
  Object.fromEntries(
    axisNames(layout).map((name) => [
      name,
      {
        type: layout[name].type ?? null,
        range: layout[name].range ?? null,
        domain: (layout[name].domain ?? [0, 1]).map(round),
        matches: layout[name].matches ?? null,
        showticklabels: layout[name].showticklabels ?? null
      }
    ])
  )

describe('the contract with the package plotly renderer', () => {
  it('reads every fixture the package writes', () => {
    expect(contract.map(([name]) => name)).toEqual(
      expect.arrayContaining([
        'series',
        'everything',
        'campaign_species_series',
        'campaign_coverage'
      ])
    )
    expect(contract.length).toBeGreaterThanOrEqual(19)
  })

  describe.each(contract)('%s', (name, document) => {
    const drawn = drawFigure(readFigure(document.spec), figureThemes.light)

    it('draws as many traces, of the same types, in the same order', () => {
      expect(drawn.data.length).toBe(document.plotly.traces.length)
      expect(drawn.data.map((t) => t.type)).toEqual(document.plotly.traces.map((t) => t.type))
    })

    it('puts each trace on the same axes with the same legend entry', () => {
      expect(traceEntries(drawn.data)).toEqual(document.plotly.traces)
    })

    it('draws the same axes, of the same types and ranges', () => {
      expect(axisEntries(drawn.layout)).toEqual(document.plotly.axes)
    })

    it('shades the same spans and draws the same rules and baselines', () => {
      expect(shapeEntries(drawn.layout)).toEqual(document.plotly.shapes)
    })

    it('labels the marks, the panels and the notes in the same places', () => {
      expect(annotationEntries(drawn.layout)).toEqual(document.plotly.annotations)
    })
  })
})

/** A fixture spec read and drawn in a theme. */
const draw = (name, theme = figureThemes.light) => drawFigure(readFigure(fixture(name).spec), theme)

/** The camelCase name the app's marks take for the package's snake_case one. */
const camel = (name) => name.replace(/_(\w)/g, (_, c) => c.toUpperCase())

describe('the theme', () => {
  const tokens = fixture('theme')

  it.each(['light', 'dark'])("names every colour the package's %s theme does", (name) => {
    const theme = figureThemes[name]
    const expected = tokens[name]
    for (const [tokenName, colour] of Object.entries(expected.tokens)) {
      expect(token(theme, tokenName), tokenName).toBe(colour)
    }
    expect(theme.categorical).toEqual(expected.categorical)
    expect(theme.sequential).toEqual(expected.sequential)
    expect(theme.diverging).toEqual(expected.diverging)
    expect(theme.marks).toEqual(
      Object.fromEntries(Object.entries(expected.marks).map(([k, v]) => [camel(k), v]))
    )
  })

  it.each(['light', 'dark'])("draws on the app's %s grounds with its grid", (name) => {
    const theme = figureThemes[name]
    expect(theme.paper).toBe(chartGrounds[name].content)
    expect(theme.plot).toBe(chartGrounds[name].plot)
    expect(theme.grid).toBe(ink[name].grid)
  })

  it.each(['light', 'dark'])('applies its tokens to a drawing in %s', (name) => {
    const theme = figureThemes[name]
    const drawn = draw('series', theme)
    const lines = drawn.data.filter((t) => t.mode === 'lines' && !t.fill)
    const bands = drawn.data.filter((t) => t.fill === 'toself')
    expect(lines.map((t) => t.line.color)).toEqual(theme.categorical.slice(0, 2))
    expect(bands.map((t) => t.fillcolor)).toEqual(
      theme.categorical.slice(0, 2).map((c) => rgba(c, theme.marks.bandOpacity))
    )
    const [event, gap, rule] = drawn.layout.shapes
    expect(event.fillcolor).toBe(rgba(theme.info, theme.marks.spanOpacity))
    expect(gap.fillcolor).toBe(rgba(theme.muted, theme.marks.gapOpacity))
    expect(rule.line.color).toBe(theme.muted)
    expect(drawn.layout.xaxis.gridcolor).toBe(theme.grid)
    expect(drawn.layout.yaxis.linecolor).toBe(theme.axis)
    expect(drawn.layout.plot_bgcolor).toBe(theme.plot)
    expect(drawn.layout.colorway).toEqual([...theme.categorical])
  })
})

describe('each primitive', () => {
  it('series: a band, a line and its lone points per group, at their instants', () => {
    const drawn = draw('series')
    const [band, line, alone] = drawn.data
    const spec = readFigure(fixture('series').spec)
    const value = spec.data.get('value').values
    expect(band.fill).toBe('toself')
    // Times at their instants, as UTC times: the series starts at midnight
    // in Helsinki (UTC+03:00), and its hover gives that wall-clock time
    expect(line.x.slice(0, 2)).toEqual(['2026-06-30T21:00:00', '2026-06-30T22:00:00'])
    expect(line.text.slice(0, 2)).toEqual(['2026-07-01 00:00', '2026-07-01 01:00'])
    expect(line.hovertemplate).toBe('(%{text}, %{y})')
    // A bin without a value breaks the line
    expect(line.y.slice(19, 23)).toEqual([value[19], null, null, value[22]])
    // The band runs along hi and back along lo
    // and breaks where a bin has none: its first run is the first 20 bins
    expect(band.y[0]).toBe(spec.data.get('hi').values[0])
    expect(band.y[39]).toBe(spec.data.get('lo').values[0])
    expect(band.y[40]).toBe(null)
    // A value between two gaps is a point: a line through it draws nothing
    expect(alone.mode).toBe('markers')
    expect(alone.x).toEqual(['2026-07-02T04:00:00'])
    expect(alone.text).toEqual(['2026-07-02 07:00'])
    expect(line.name).toBe('Malonic acid')
    expect(drawn.data[4].name).toBe('C3H4O4 $I$ &lt;b&gt;')
    expect(drawn.layout.yaxis.type).toBe('log')
  })

  it('strip: one bar per cell from its time, the marked cells flagged, the first row on top', () => {
    const drawn = draw('strip')
    const [cells, marked, bar] = drawn.data
    const spec = readFigure(fixture('strip').spec)
    expect(cells.orientation).toBe('h')
    expect(new Set(cells.x)).toEqual(new Set([3_600_000]))
    expect(cells.base[0]).toBe(spec.data.get('t').values[0].instant)
    expect(cells.customdata[0]).toBe(
      spec.data.get('t').values[0].wall.replace('T', ' ').slice(0, 16)
    )
    expect(cells.hovertemplate).toBe('%{customdata}<br>%{y}<extra></extra>')
    expect(marked.marker.color).toBe(figureThemes.light.warning)
    // A flagged cell's hover: the time of its centre in the zone, and its row
    expect(marked.customdata[0]).toMatch(/^2026-07-0\d \d\d:30$/)
    expect(marked.hovertemplate).toBe('%{customdata}<br>%{y}')
    expect(marked.name).toBe('acquired, in no batch')
    expect(bar.marker.showscale).toBe(true)
    const rows = [...new Set(spec.data.get('stream').values)]
    expect(drawn.layout.yaxis.categoryarray).toEqual([...rows].reverse())
  })

  it('heatmap: a cell per x and y, the gap cells in the gap tint, one legend entry for them', () => {
    const drawn = draw('heatmap')
    const [cells, gaps, key, weekly] = drawn.data
    expect(cells.type).toBe('heatmap')
    expect(cells.z.length).toBe(cells.y.length)
    expect(cells.z[0].length).toBe(cells.x.length)
    // A log colour scale: z is the value's log10, the hover the value itself
    const at = cells.z.flat().findIndex((v) => v !== null)
    expect(Number(cells.customdata.flat()[at])).toBeCloseTo(10 ** cells.z.flat()[at], -1)
    expect(gaps.z.flat().filter((v) => v === 1).length).toBeGreaterThan(0)
    expect(gaps.colorscale[0][1]).toBe(
      rgba(figureThemes.light.muted, figureThemes.light.marks.gapCellOpacity)
    )
    expect(key.name).toBe('no samples')
    expect(weekly.zmin).toBe(-weekly.zmax)
  })

  it('scatter: points by size, the largest behind, the hollow ones clear, a size legend', () => {
    const drawn = draw('scatter')
    const [points, , legendLarge, legendSmall, labels] = drawn.data
    expect(points.marker.size.slice(0, 2)).toEqual([18, 12.727922061357857])
    expect(points.x.slice(0, 3)).toEqual([0.5, 0.3, 1.0])
    expect([legendLarge.name, legendSmall.name]).toEqual(['50000', '10000'])
    expect(labels.text).toEqual(['C6HxOy', 'C10HxOy', 'C4HxOy'])
    const hollowPanel = drawn.data.find((t) => t.xaxis === 'x2' && t.mode === 'markers')
    const clear = hollowPanel.marker.color.filter((c) => c === 'transparent')
    expect(clear.length).toBe(3)
  })

  it("sticks: from zero, by sign on the diverging ramp's ends, the marked ones flagged", () => {
    const drawn = draw('sticks')
    const theme = figureThemes.light
    const bySign = drawn.data.filter((t) => t.xaxis === 'x2' && t.mode === 'lines')
    expect(bySign.map((t) => t.line.color).sort()).toEqual(
      [theme.diverging[0], theme.diverging.at(-1)].sort()
    )
    expect(bySign[0].y.slice(0, 3)[0]).toBe(0)
    expect(drawn.layout.shapes.filter((s) => s.y0 === 0 && s.y1 === 0)).toHaveLength(2)
    expect(drawn.data.find((t) => t.marker?.symbol === 'diamond').name).toBe('only in one period')
  })

  it('bars: side by side with their intervals, or stacked on the group before', () => {
    const drawn = draw('bars')
    const [assigned, candidate, intervals, stackedA, stackedC] = drawn.data
    expect(assigned.x).toEqual([-0.2, 0.8, 1.8])
    expect(candidate.x).toEqual([0.2, 1.2, 2.2])
    expect(intervals.error_y.array.map((v) => Math.round(v * 1e9) / 1e9)).toEqual([
      12, 12, 12, 4.5, 4.5, 4.5
    ])
    expect(stackedC.base).toEqual(stackedA.y)
    expect(drawn.layout.xaxis.ticktext).toEqual(['Jul 1', 'Jul 2', 'Jul 3'])
  })

  it('box: a box per category from its quartiles, the hollow ones a trace of their own', () => {
    const drawn = draw('box')
    const boxes = drawn.data.filter((t) => t.type === 'box')
    expect(boxes.every((b) => b.boxpoints === false && b.boxmean === true)).toBe(true)
    expect(boxes.filter((b) => b.fillcolor === 'transparent')).toHaveLength(1)
    expect(drawn.data.at(-1).name).toBe('fewer than 10 samples')
  })

  it('table: cells in their formats, the marked rows shaded, the rows capped', () => {
    const drawn = draw('table')
    const [table] = drawn.data
    const rows = table.cells.values[0].map((_, r) => table.cells.values.map((c) => c[r]))
    // As the package's table reads (render/common.py, table)
    expect(rows).toEqual([
      ['Malonic acid', '1.23e+04', '150%', '120', '2026-07-01 08:00', 'no'],
      ['C3H4O4 $I$ &lt;b&gt;', '0.00123', '25%', '80', '2026-07-02 08:00', 'yes'],
      ['Nitrate', '5.5', '200%', '60', '2026-07-03 08:00', 'no'],
      ['Iodide', '', '100%', '40', '2026-07-04 08:00', 'no']
    ])
    expect(table.header.values).toEqual([
      '<b>name</b>',
      '<b>Median</b>',
      '<b>Last / first</b>',
      '<b>n</b>',
      '<b>First seen</b>',
      '<b>new</b>'
    ])
    const fills = table.cells.fill.color[0]
    expect(fills.filter((f) => f !== figureThemes.light.paper)).toHaveLength(1)
    expect(fills[1]).not.toBe(figureThemes.light.paper)
    expect(drawn.layout.annotations.at(-1).text).toBe(
      'Panel 1 shows the first 4 of 6 rows.<br>Panel 1 shades the rows read differently after the run change.'
    )
  })
})

/** A fixture's spec, changed by `change` before it is drawn. */
const changed = (name, change) => {
  const spec = structuredClone(fixture(name).spec)
  change(spec)
  return drawFigure(readFigure(spec), figureThemes.light)
}

/** A column of a spec's frame, by name. */
const columnOf = (spec, name) => spec.data.columns.find((c) => c.name === name)

describe('what no fixture reaches', () => {
  it('draws a line in time order, whatever order the frame holds its rows in', () => {
    const drawn = changed('series', (spec) => {
      for (const column of spec.data.columns) column.values.reverse()
    })
    const line = drawn.data.find((t) => t.name === 'Malonic acid' && t.mode === 'lines')
    expect(line.x.slice(0, 2)).toEqual(['2026-06-30T21:00:00', '2026-06-30T22:00:00'])
  })

  it('leaves a gap where a log axis cannot draw a value, and draws it on a linear one', () => {
    const zero = (scale) =>
      changed('series', (spec) => {
        columnOf(spec, 'value').values[0] = 0
        spec.panels[0].axes.y.scale = scale
      }).data[1].y[0]
    expect(zero('log')).toBe(null)
    expect(zero('linear')).toBe(0)
  })

  it('takes the categories in their order, not the order the rows give them', () => {
    const drawn = changed('series', (spec) => columnOf(spec, 'key').categories.reverse())
    const names = drawn.data.filter((t) => t.showlegend).map((t) => t.name)
    expect(names).toEqual(['C3H4O4 $I$ &lt;b&gt;', 'Malonic acid'])
  })

  it("sizes a strip's cells by its smallest step without a width", () => {
    const spec = {
      figure_spec_version: 1,
      id: 'strip',
      title: 'Strip',
      panels: [
        { primitive: 'strip', encodings: { x: 't', y: 'stream' }, options: {}, axes: {}, where: {} }
      ],
      data: {
        length: 3,
        columns: [
          {
            name: 't',
            type: 'time',
            tz: 'Europe/Helsinki',
            values: [
              '2026-07-01T00:00:00+03:00',
              '2026-07-01T00:30:00+03:00',
              '2026-07-01T02:00:00+03:00'
            ]
          },
          { name: 'stream', type: 'text', values: ['a', 'a', 'b'] }
        ]
      }
    }
    const drawn = drawFigure(readFigure(spec), figureThemes.light)
    expect(drawn.data[0].x).toEqual([1_800_000, 1_800_000, 1_800_000])
    expect(drawn.layout.xaxis.range).toEqual(['2026-06-30T21:00:00', '2026-06-30T23:30:00'])
  })

  it('draws a lone heatmap cell a day wide on a time axis, by its centre', () => {
    const drawn = changed('heatmap', (spec) => {
      const t = columnOf(spec, 't')
      t.values = t.values.map((v) => (v === null ? null : t.values[0]))
    })
    const [cells] = drawn.data
    expect(cells.x).toBeUndefined()
    expect(cells.x0).toBe(readFigure(fixture('heatmap').spec).data.get('t').values[0].instant)
    expect(cells.dx).toBe(86_400_000)
  })

  it('centres a diverging scale on the centre option, its ends as far either side', () => {
    // A centre under every value: the low end is as far under it as the
    // highest value is over it, well under the lowest value
    const drawn = changed('heatmap', (spec) => {
      spec.panels[1].options.centre = -10
    })
    const weekly = drawn.data.at(-1)
    const change = readFigure(fixture('heatmap').spec).data.get('change').values
    const highest = Math.max(...change.filter(Number.isFinite))
    expect(weekly.zmax).toBeCloseTo(highest, 9)
    expect(weekly.zmin).toBeCloseTo(-20 - highest, 9)
  })

  it('ticks a log colour scale inside one decade at 1, 2 and 5 times its powers', () => {
    const drawn = changed('scatter', (spec) => {
      spec.panels[0].axes.colour.scale = 'log'
    })
    expect(drawn.data[1].marker.colorbar.ticktext).toEqual(['5', '10'])
  })

  it('moves the legend past a colour bar', () => {
    expect(draw('series').layout.legend.x).toBe(1.02)
    expect(draw('heatmap').layout.legend.x).toBeCloseTo(1.12, 9)
  })

  it("autoranges an axis without a range, which BaseChartPlotly's redraw keeps", () => {
    const series = draw('series').layout
    expect([series.xaxis.autorange, series.yaxis.autorange]).toEqual([true, true])
    const strip = draw('strip').layout
    expect(strip.xaxis.range).toHaveLength(2)
    expect(strip.xaxis.autorange).toBeUndefined()
  })
})

// A week of species series, one panel each, with two of them made one
// compound under two adducts: the facet a host lays out.
const facetedSpec = () => {
  const spec = structuredClone(fixture('campaign_species_series').spec)
  const [, second, third] = spec.summary.species
  second.formula = 'C4H2O4S'
  second.mechanism = '[M+I]-'
  third.formula = 'C4H2O4S'
  third.mechanism = '[M+Br]-'
  return spec
}

/** The line traces of a drawing, one per series, by the subplot they are on. */
const linesBySubplot = (drawn) => {
  const out = {}
  for (const trace of drawn.data) {
    if (trace.customdata && trace.mode === 'lines') (out[trace.xaxis] ??= []).push(trace.name)
  }
  return out
}

describe('facets', () => {
  const keys = ['ion:ti0003', 'formula:C10H15NO6|[M+I]-']

  it("reads each series' adduct from the figure's summary", () => {
    const fig = readFigure(facetedSpec())
    expect(facetValues(fig)).toEqual(['[M+I]-', '[M+Br]-'])
  })

  it('overlays a compound: one trace per facet in one panel, the facet in the legend', () => {
    const fig = faceted(readFigure(facetedSpec()), { mode: 'overlay' })
    expect(fig.panels.map((p) => p.title)).toEqual(['reagent ion', 'C4H2O4S'])
    expect(fig.panels[1].where.key).toEqual(keys)
    expect(linesBySubplot(drawFigure(fig, figureThemes.light))).toEqual({
      x: ['reagent ion'],
      x2: ['compound 03 [M+I]-', 'C10H15NO6 [M+Br]-']
    })
  })

  it('keeps the run rule a later panel of the compound carried on the panel it merges into', () => {
    // The target ion's panel comes first and has no rule; the formula's, whose
    // series the engine run moves, has it (series.py puts rules only there).
    const spec = facetedSpec()
    expect(spec.panels.map((p) => p.options.rules.length)).toEqual([0, 0, 1])
    const fig = faceted(readFigure(spec), { mode: 'overlay' })
    expect(fig.panels[1].options.rules).toEqual(spec.panels[2].options.rules)
    // The episode both panels shade is shaded once, not twice
    expect(fig.panels[1].options.spans).toEqual(spec.panels[1].options.spans)
    const drawn = drawFigure(fig, figureThemes.light)
    const on = (xref) => drawn.layout.shapes.filter((s) => s.xref === xref).map((s) => s.type)
    expect(on('x2')).toEqual(['rect', 'line'])
    expect(drawn.layout.annotations.filter((a) => a.xref === 'x2').map((a) => a.text)).toEqual([
      'episode',
      'engine run: mascope 0.6.0'
    ])
    // The formula's panel first: the same marks
    const swapped = structuredClone(spec)
    swapped.panels = [spec.panels[0], spec.panels[2], spec.panels[1]]
    const other = faceted(readFigure(swapped), { mode: 'overlay' }).panels[1].options
    expect([other.rules, other.spans]).toEqual([
      fig.panels[1].options.rules,
      fig.panels[1].options.spans
    ])
    // Both panels with the rule, and a gap only the later one shades: one rule, both spans
    const both = structuredClone(spec)
    both.panels[1].options.rules = structuredClone(spec.panels[2].options.rules)
    const gap = {
      start: '2026-06-05T00:00:00+03:00',
      end: '2026-06-05T06:00:00+03:00',
      kind: 'gap',
      label: ''
    }
    both.panels[2].options.spans.push(gap)
    const marks = faceted(readFigure(both), { mode: 'overlay' }).panels[1].options
    expect(marks.rules).toEqual(spec.panels[2].options.rules)
    expect(marks.spans).toEqual([...spec.panels[2].options.spans, gap])
  })

  it('leaves a name that already carries its adduct as it is', () => {
    // species.py names two species sharing a name with their mechanism appended
    const spec = facetedSpec()
    const names = spec.data.columns.find((c) => c.name === 'name')
    const renamed = { 'compound 03': 'C4H2O4S [M+I]-', C10H15NO6: 'C4H2O4S [M+Br]-' }
    names.values = names.values.map((v) => renamed[v] ?? v)
    const fig = faceted(readFigure(spec), { mode: 'overlay' })
    expect(linesBySubplot(drawFigure(fig, figureThemes.light))).toEqual({
      x: ['reagent ion'],
      x2: ['C4H2O4S [M+I]-', 'C4H2O4S [M+Br]-']
    })
  })

  it('splits a compound overlaid in one panel into a panel per facet', () => {
    const spec = facetedSpec()
    spec.panels = [{ ...spec.panels[0], title: '', where: { key: keys } }]
    const fig = faceted(readFigure(spec), { mode: 'split' })
    expect(fig.panels.map((p) => [p.title, p.where.key])).toEqual([
      ['[M+I]-', [keys[0]]],
      ['[M+Br]-', [keys[1]]]
    ])
    expect(linesBySubplot(drawFigure(fig, figureThemes.light))).toEqual({
      x: ['compound 03'],
      x2: ['C10H15NO6']
    })
  })

  it('keeps one facet alone, and the series without a facet', () => {
    const spec = facetedSpec()
    const fig = faceted(readFigure(spec), { mode: 'one', facet: '[M+Br]-' })
    expect(fig.panels.map((p) => p.title)).toEqual(['reagent ion', 'C10H15NO6'])
    const first = faceted(readFigure(spec), { mode: 'one' })
    expect(first.panels.map((p) => p.title)).toEqual(['reagent ion', 'compound 03'])
  })

  it('leaves a figure whose series carry no facet as it is', () => {
    const fig = readFigure(fixture('series').spec)
    expect(faceted(fig, { mode: 'split' })).toBe(fig)
    expect(() => faceted(fig, { mode: 'stacked' })).toThrow('no facet mode stacked')
  })
})

describe('time axes', () => {
  it.each(tickCases.cases.map((c) => [c.case, c]))(
    "ticks as the package's rule does: %s",
    (_, c) => {
      const ticks = timeTicks(Date.parse(c.start), Date.parse(c.end), c.zone, c.width)
      expect(
        ticks.map((t) => ({
          at: new Date(t.at).toISOString().replace('.000Z', 'Z'),
          label: t.label
        }))
      ).toEqual(c.ticks)
    }
  )

  it('ticks the second reading of an hour the range starts inside', () => {
    // From the first 03:30 on the night the clocks go back, 30 hours on: the
    // wall clock runs back to before the time the range starts at.
    const [first] = timeTicks(
      Date.parse('2026-10-25T00:30:00Z'),
      Date.parse('2026-10-26T06:30:00Z'),
      'Europe/Helsinki',
      1118
    )
    expect(first).toEqual({ at: Date.parse('2026-10-25T01:00:00Z'), label: '03:00' })
  })

  it('places two instants of a repeated hour an hour apart, and tells them apart in the hover', () => {
    const drawn = draw('clock_back')
    const [line] = drawn.data
    const at = line.text.findIndex((t) => t.startsWith('2026-10-25 03:00'))
    expect(line.text.slice(at, at + 2)).toEqual([
      '2026-10-25 03:00 (UTC+03:00)',
      '2026-10-25 03:00 (UTC+02:00)'
    ])
    expect(line.x.slice(at, at + 2)).toEqual(['2026-10-25T00:00:00', '2026-10-25T01:00:00'])
    // The strip's cells and the heatmap's columns say it the same way
    const strip = drawn.data.find((t) => t.type === 'bar')
    expect(strip.customdata).toContain('2026-10-25 03:00 (UTC+02:00)')
    const heatmap = drawn.data.find((t) => t.type === 'heatmap')
    expect(heatmap.text[0][at]).toBe('2026-10-25 03:00 (UTC+03:00)')
    expect(heatmap.hovertemplate).toBe('x: %{text}<br>y: %{y}<br>z: %{customdata}<extra></extra>')
  })

  it('leaves out the hour the clocks skip', () => {
    const [line] = draw('clock_forward').data
    expect(line.text.some((t) => t.includes(' 03:'))).toBe(false)
    expect(line.text).toContain('2026-03-29 04:00')
  })

  it('ticks each time axis in its zone over the range every panel sharing it reaches', () => {
    const { layout } = draw('clock_back')
    expect(layout.meta).toEqual({
      mascope_time_axes: {
        xaxis: 'Europe/Helsinki',
        xaxis2: 'Europe/Helsinki',
        xaxis3: 'Europe/Helsinki'
      }
    })
    // The package's ticks (render.plotly draws these for the fixture)
    expect(layout.xaxis.tickmode).toBe('array')
    expect(layout.xaxis.tickvals).toEqual([
      '2026-10-24T21:00:00',
      '2026-10-24T23:00:00',
      '2026-10-25T02:00:00',
      '2026-10-25T04:00:00'
    ])
    expect(layout.xaxis.ticktext).toEqual(['Oct-25', '02:00', '04:00', '06:00'])
    for (const name of ['xaxis2', 'xaxis3']) {
      expect([layout[name].tickvals, layout[name].ticktext]).toEqual([
        layout.xaxis.tickvals,
        layout.xaxis.ticktext
      ])
    }
    // Without shared x, each axis ticks its own panel's reach; shared, all alike
    const apart = draw('everything').layout
    expect(apart.xaxis.ticktext).toEqual(['Jul', '02'])
    expect(apart.xaxis2.ticktext).toEqual(['Jul', '02', '03'])
    const shared = changed('everything', (spec) => {
      spec.share_x = true
    }).layout
    expect(shared.xaxis.tickvals).toEqual(shared.xaxis2.tickvals)
    expect(shared.xaxis3.tickvals).toEqual(shared.xaxis2.tickvals)
    // A figure with no time axis names none
    expect(draw('scatter').layout.meta).toBeUndefined()
  })

  it('ticks a drawn figure again when its range or size changes, and leaves any other alone', () => {
    const handlers = []
    const plot = {
      layout: draw('clock_back').layout,
      _fullLayout: {
        xaxis: { range: ['2026-10-24T23:30:00', '2026-10-25T01:30:00'], _length: 880 }
      },
      on: (name, handler) => handlers.push([name, handler])
    }
    const Plotly = { relayout: vi.fn() }
    followTimeTicks(plot, Plotly)
    // Half-hour ticks across the repeated hour, at the size drawn
    expect(Plotly.relayout).toHaveBeenCalledTimes(1)
    const [target, patch] = Plotly.relayout.mock.calls[0]
    expect(target).toBe(plot)
    expect(patch['xaxis.ticktext']).toEqual(['02:30', '03:00', '03:30', '03:00', '03:30'])
    expect(patch['xaxis.tickvals'][0]).toBe('2026-10-24T23:30:00')
    // A zoom ticks again; its own patch does not, nor a second follow's handler
    followTimeTicks(plot, Plotly)
    expect(handlers).toHaveLength(1)
    const [[event, relayout]] = handlers
    expect(event).toBe('plotly_relayout')
    plot._fullLayout.xaxis.range = ['2026-10-25T00:00:00', '2026-10-25T00:10:00']
    relayout({ 'xaxis.range[0]': '2026-10-25T00:00:00' })
    expect(Plotly.relayout.mock.calls.at(-1)[1]['xaxis.ticktext'][0]).toBe('03:00')
    const calls = Plotly.relayout.mock.calls.length
    relayout(patch)
    expect(Plotly.relayout.mock.calls.length).toBe(calls)
    // A chart whose layout names no time axis
    const other = { layout: { xaxis: {} }, on: vi.fn() }
    followTimeTicks(other, Plotly)
    expect(other.on).not.toHaveBeenCalled()
    expect(Plotly.relayout.mock.calls.length).toBe(calls)
  })
})

describe('time axes, what no fixture reaches', () => {
  it("ticks the reach of a span past the panel's data", () => {
    const drawn = changed('series', (spec) => {
      spec.panels[0].options.spans[0].end = '2026-07-05T00:00:00+03:00'
    })
    const last = readFigure(fixture('series').spec).data.get('t').values.at(-1).instant
    expect(drawn.layout.xaxis.tickvals.at(-1) > last).toBe(true)
  })

  it("ticks a heatmap's time axis half a cell past the centres at either end", () => {
    const at = (day) => `2026-07-0${day}T00:00:00+03:00`
    const drawn = changed('heatmap', (spec) => {
      const t = columnOf(spec, 't')
      t.values = t.values.map((v, i) => (v === null ? null : at(1 + (i % 2))))
    })
    // Two cells a day apart: their edges are noon the day before and the day after
    expect(drawn.layout.xaxis.tickvals[0]).toBe('2026-06-30T09:00:00')
    expect(drawn.layout.xaxis.ticktext[0]).toBe('12:00')
    expect(drawn.layout.xaxis.tickvals.at(-1)).toBe('2026-07-02T09:00:00')
    // A lone cell is a day wide
    const lone = changed('heatmap', (spec) => {
      const t = columnOf(spec, 't')
      t.values = t.values.map((v) => (v === null ? null : t.values[0]))
    })
    expect(lone.layout.xaxis.tickvals[0] < '2026-06-30T21:00:00').toBe(true)
    expect(lone.layout.xaxis.tickvals.at(-1) > '2026-06-30T21:00:00').toBe(true)
  })

  it('ticks a time y axis by the panel height, and hovers a cell by its time there', () => {
    const drawn = changed('heatmap', (spec) => {
      spec.panels[0].encodings = { ...spec.panels[0].encodings, x: 'mz', y: 't' }
    })
    // A panel 250 px tall takes at most three ticks
    expect(drawn.layout.yaxis.ticktext).toEqual(['Jul-01', '12:00'])
    expect(drawn.layout.meta.mascope_time_axes).toEqual({ yaxis: 'Europe/Helsinki' })
    const [cells] = drawn.data
    expect(cells.hovertemplate).toBe('x: %{x}<br>y: %{text}<br>z: %{customdata}<extra></extra>')
    expect(cells.text[1]).toEqual(cells.x.map(() => '2026-07-01 01:00'))
  })

  it('hovers a cell by both its times where both axes are times', () => {
    const drawn = changed('heatmap', (spec) => {
      spec.panels[0].encodings = { ...spec.panels[0].encodings, y: 't' }
    })
    const [cells] = drawn.data
    expect(cells.hovertemplate).toBe('x: %{text}<br>z: %{customdata}<extra></extra>')
    expect(cells.text[1][2]).toBe('2026-07-01 02:00<br>y: 2026-07-01 01:00')
  })

  it('names a time axis with no marks, which has no ticks to take', () => {
    const drawn = changed('series', (spec) => {
      spec.panels[0].where = { key: ['none'] }
      spec.panels[0].options.spans = []
      spec.panels[0].options.rules = []
    })
    expect(drawn.layout.meta).toEqual({ mascope_time_axes: { xaxis: 'Europe/Helsinki' } })
    expect(drawn.layout.xaxis.tickvals).toBeUndefined()
    // A heatmap's time y axis without a cell, as the package names it
    const empty = changed('heatmap', (spec) => {
      spec.panels[0].encodings = { ...spec.panels[0].encodings, x: 'mz', y: 't' }
      spec.panels[0].where = { part: ['none'] }
    })
    expect(empty.layout.meta).toEqual({ mascope_time_axes: { yaxis: 'Europe/Helsinki' } })
    expect(empty.layout.yaxis.tickvals).toBeUndefined()
  })

  it("keeps plotly's trace box off the hover of a line without a name", () => {
    const drawn = changed('series', (spec) => {
      delete spec.panels[0].encodings.group
      delete spec.panels[0].encodings.name
    })
    const line = drawn.data.find((t) => t.mode === 'lines' && !t.fill)
    expect(line.hovertemplate).toBe('(%{text}, %{y})<extra></extra>')
  })

  it('writes a time with seconds to the second in a hover', () => {
    expect(hoverTimes([parseTime('2026-07-01T06:00:30+03:00'), null], 'Europe/Helsinki')).toEqual([
      '2026-07-01 06:00:30',
      null
    ])
  })
})

describe('crowded point labels', () => {
  const texts = (drawn, xref) => [
    ...drawn.data.filter((t) => t.mode === 'text' && t.xaxis === xref).flatMap((t) => t.text),
    ...drawn.layout.annotations.filter((a) => a.xref === xref).map((a) => a.text)
  ]

  it('moves a label a line out, or two, and drops the weaker one past that', () => {
    const drawn = draw('crowded')
    const [first] = drawn.data.filter((t) => t.mode === 'text')
    expect(first.text).toEqual(['peak-1', 'neg-1', 'far'])
    const moved = drawn.layout.annotations.filter((a) => a.xref === 'x')
    expect(moved.map((a) => [a.text, a.yanchor, Math.round(a.yshift * 100) / 100])).toEqual([
      ['peak-2', 'bottom', 19.63],
      ['peak-3', 'bottom', 33.93],
      ['neg-2', 'top', -5.33],
      ['neg-3', 'top', -19.63]
    ])
    // Its mark keeps its hover
    expect(moved[0].hovertext).toBe('the stick or point peak-2')
    // The eighth label has no room left: dropped, as the package drops it
    expect(texts(drawn, 'x')).not.toContain('peak-4')
  })

  const moved = (drawn, xref) =>
    drawn.layout.annotations.filter((a) => a.xref === xref).map((a) => a.text)

  it("keeps the spec's y range where a label moved", () => {
    const drawn = changed('crowded', (spec) => {
      spec.panels[1].axes.y.range = [0.4, 1.6]
    })
    expect(drawn.layout.yaxis2.range).toEqual([0.4, 1.6])
    expect(moved(drawn, 'x2')).toEqual(['beta', 'gamma'])
  })

  it("places the labels on the spec's y range, which may leave them room", () => {
    // Zoomed in, the three tips stand a line apart: no label moves
    const zoomed = (change) =>
      changed('crowded', (spec) => {
        spec.panels[1].axes.y.range = [0.99, 1.001]
        change(spec.panels[1].axes)
      })
    expect(
      moved(
        zoomed(() => {}),
        'x2'
      )
    ).toEqual([])
    // On a log axis the range is read as its logarithm
    const log = zoomed((axes) => (axes.y.scale = 'log'))
    expect(moved(log, 'x2')).toEqual([])
    expect(log.layout.yaxis2.range).toEqual([-0.004364805402450088, 0.0004340774793185929])
  })

  // The moves and ranges below are what the package's plotly renderer draws
  // for the same changed specs.
  it('places a label on a log x axis by its logarithm', () => {
    // Close on a log axis, far apart on a linear one
    const drawn = changed('crowded', (spec) => {
      columnOf(spec, 'x').values.splice(8, 4, 10, 14, 18, 1000)
      spec.panels[1].axes.x.scale = 'log'
    })
    expect(moved(drawn, 'x2')).toEqual(['beta'])
    const beta = drawn.layout.annotations.find((a) => a.text === 'beta')
    expect(beta.x).toBeCloseTo(Math.log10(14), 12)
  })

  it('places a label on a log y axis by its logarithm, and makes room in log units', () => {
    const drawn = changed('crowded', (spec) => {
      columnOf(spec, 'y').values.splice(8, 4, 10, 13, 0.6, 0.5)
      spec.panels[1].axes.y.scale = 'log'
    })
    // The largest, 13, is placed first: 10 moves
    expect(moved(drawn, 'x2')).toEqual(['alpha'])
    const alpha = drawn.layout.annotations.find((a) => a.text === 'alpha')
    expect([alpha.x, alpha.y]).toEqual([1, Math.log10(10)])
    expect(drawn.layout.yaxis2.range).toEqual([-0.3717786630625221, 1.6792443663059289])
  })

  it('keeps zero in the range of sticks that all stand above it', () => {
    const drawn = changed('crowded', (spec) => {
      const y = columnOf(spec, 'y').values
      for (let i = 4; i < 7; i++) y[i] = -y[i]
    })
    expect(moved(drawn, 'x')).toEqual(['peak-2', 'peak-3'])
    expect(drawn.layout.yaxis.range).toEqual([-50, 1399.5135419404032])
  })

  it('draws a label and its hover as written, never as markup', () => {
    const drawn = changed('crowded', (spec) => {
      for (const name of ['name', 'hover']) {
        const column = columnOf(spec, name)
        column.values = column.values.map((v) => `<b>${v}</b>`)
      }
    })
    const first = drawn.data.find((t) => t.mode === 'text')
    const moved = drawn.layout.annotations.filter((a) => a.xref === 'x' && a.yshift)
    expect(moved.length).toBeGreaterThan(0)
    const said = [...first.text, ...first.hovertext, ...moved.flatMap((a) => [a.text, a.hovertext])]
    for (const text of said) expect(text).toMatch(/^&lt;b&gt;/)
  })

  it('draws labels that do not collide as before', () => {
    const drawn = changed('crowded', (spec) => {
      spec.panels[1].options.top_n = 1
    })
    expect(drawn.layout.annotations.filter((a) => a.xref === 'x2')).toEqual([])
    expect(drawn.layout.yaxis2.range).toBeUndefined()
  })
})

describe('reading a document', () => {
  it('refuses a later spec version, whose vocabulary it may not know', () => {
    const spec = { ...fixture('series').spec, figure_spec_version: 2 }
    expect(() => readFigure(spec)).toThrow('version 2')
    expect(() => readFigure({})).toThrow('not a Figure spec')
  })

  it('reads a time at its wall-clock time and its instant', () => {
    const t = parseTime('2026-07-01T06:00:00.250000+03:00')
    expect(t.wall).toBe('2026-07-01T06:00:00.250000')
    // Where plotly.js places it: its UTC time
    expect(t.instant).toBe('2026-07-01T03:00:00.250000')
    expect(t.ms).toBe(Date.UTC(2026, 6, 1, 3, 0, 0, 250))
    // The clock change: an hour after 03:30 on the last Sunday of October the
    // clock reads 03:30 again, an instant an hour on
    const before = parseTime('2026-10-25T03:30:00+03:00').ms
    expect(hoverTimes([before, before + 3_600_000, before + 1500], 'Europe/Helsinki')).toEqual([
      '2026-10-25 03:30 (UTC+03:00)',
      '2026-10-25 03:30 (UTC+02:00)',
      '2026-10-25 03:30:01 (UTC+03:00)'
    ])
  })

  it.each([
    [12345.678, '.3g', '1.23e+04'],
    [0.00123, '.3g', '0.00123'],
    [1.5, '.0%', '150%'],
    [1234567.891, ',.2f', '1,234,567.89'],
    [0.000012345, 'g', '1.2345e-05'],
    [1e16, 'g', '1e+16'],
    [123456789, 'g', '1.23457e+08'],
    [5, '.3', '5.0'],
    [1234, '.3', '1.23e+03'],
    [0.5, '.2e', '5.00e-01'],
    [1234567, ',d', '1,234,567'],
    [2.5, 'd', '2'],
    [-0, 'g', '-0'],
    [100000, 'g', '100000'],
    [0.0001, 'g', '0.0001'],
    [9.9999, '.3g', '10'],
    [0.1, '.1%', '10.0%']
  ])('formats %s with %s as Python does: %s', (value, spec, text) => {
    expect(formatNumber(value, spec)).toBe(text)
  })
})

describe('FigureRenderer', () => {
  const mountRenderer = (props = {}) =>
    mount(FigureRenderer, {
      props: { id: 'figure', spec: fixture('campaign_species_series').spec, ...props }
    })

  it('hands BaseChartPlotly the drawing, its title and subtitle, at the figure height', () => {
    const wrapper = mountRenderer()
    const base = wrapper.findComponent({ name: 'BaseChartPlotly' })
    const drawn = draw('campaign_species_series')
    expect(base.props('title')).toBe('Species over time')
    expect(base.props('subtitle')).toBe(drawn.subtitle)
    expect(base.props('data')).toHaveLength(drawn.data.length)
    expect(wrapper.attributes('style')).toContain(`height: ${drawn.height}px`)
    expect(mountRenderer({ height: '100%' }).attributes('style')).toContain('height: 100%')
  })

  it('emits the series key and the time of a clicked point', async () => {
    const wrapper = mountRenderer()
    const base = wrapper.findComponent({ name: 'BaseChartPlotly' })
    const line = base.props('data').find((t) => t.name === 'C10H15NO6')
    const index = line.y.findIndex((v) => v !== null)
    // What BaseChartPlotly emits: Plotly's clicked point, spread
    base.vm.$emit('click', {
      x: line.x[index],
      y: line.y[index],
      customdata: line.customdata[index]
    })
    expect(wrapper.emitted('point')).toEqual([
      [
        'formula:C10H15NO6|[M+I]-',
        readFigure(fixture('campaign_species_series').spec)
          .data.get('t')
          .values.find((t) => t.instant === line.x[index]).iso
      ]
    ])
    // A click on what is no series' point says nothing
    base.vm.$emit('click', { x: 0, y: 0, customdata: 'Jul 1' })
    base.vm.$emit('click', { x: 0, y: 0 })
    expect(wrapper.emitted('point')).toHaveLength(1)
  })

  it('emits nothing for a click on a chart whose x is not a time', () => {
    // A diurnal profile's x is the hour of day, which names no sample
    const wrapper = mountRenderer({ spec: fixture('campaign_diurnal').spec })
    const base = wrapper.findComponent({ name: 'BaseChartPlotly' })
    const line = base.props('data').find((t) => t.customdata && t.mode === 'lines')
    const index = line.y.findIndex((v) => v !== null)
    expect(line.customdata[index]).toEqual(['ion:ti0000', null])
    base.vm.$emit('click', {
      x: line.x[index],
      y: line.y[index],
      customdata: line.customdata[index]
    })
    expect(wrapper.emitted('point')).toBeUndefined()
  })

  it('draws in the theme the app is in, and again when it changes', async () => {
    const app = useApp()
    const wrapper = mountRenderer()
    const colour = () =>
      wrapper.findComponent({ name: 'BaseChartPlotly' }).props('data')[1].line.color
    expect(colour()).toBe(figureThemes.light.categorical[0])
    app.ui.darkmode.active = true
    await nextTick()
    expect(colour()).toBe(figureThemes.dark.categorical[0])
    app.ui.darkmode.active = false
  })

  it('lays the facets out as the host says', async () => {
    const wrapper = mountRenderer({ spec: facetedSpec(), facets: 'one', facet: '[M+Br]-' })
    const names = () =>
      wrapper
        .findComponent({ name: 'BaseChartPlotly' })
        .props('data')
        .filter((t) => t.customdata && t.mode === 'lines')
        .map((t) => t.name)
    expect(names()).toEqual(['reagent ion', 'C10H15NO6'])
    await wrapper.setProps({ facets: 'overlay', facet: null })
    expect(names()).toEqual(['reagent ion', 'compound 03 [M+I]-', 'C10H15NO6 [M+Br]-'])
  })

  it('says why in place of a figure it cannot read', () => {
    const wrapper = mountRenderer({ spec: { ...fixture('series').spec, figure_spec_version: 2 } })
    expect(wrapper.findComponent({ name: 'BaseChartPlotly' }).exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('version 2')
  })
})
