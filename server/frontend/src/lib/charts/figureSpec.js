// A Figure spec as plotly.js traces and a layout: the mapping behind
// FigureRenderer.vue. Pure: no Vue, no plotly.js.
//
// The visual digests' package draws a spec with plotly too, for its HTML
// dashboard (libraries/viz/src/mascope_viz/render/plotly.py, with what both
// its renderers share in render/common.py). This module draws the same spec
// the same way, trace for trace: the same traces in the same order, the same
// legend entries, the same axes, so a spec looks the same in the app and in
// `dashboard.html`. The contract test
// (tests/unit/lib/charts/figureRenderer.spec.js) renders the package's fixture
// specs here and compares what the package drew of each. Where the package
// sizes a figure in pixels, the app sizes it by its container
// (BaseChartPlotly.vue), so the layout here holds no height.
//
// Times: plotly.js has no zones, so a time is placed at its instant, given as
// its UTC time, and a time axis' ticks and hovers are written in its column's
// zone, as the package draws them: an hour is always as long, and a clock
// change shows as an hour's label repeated or missing. The ticks are those of
// the axis' full range; BaseChartPlotly ticks it again by the same rule
// (timeTicks.js) when its range or size changes.

import {
  duration,
  escape,
  flags,
  formatNumber,
  hasSeconds,
  hoverTimes,
  kinds,
  label,
  missing,
  numbers,
  onScale,
  ordered,
  powerText,
  rowsOf,
  timeText,
  parseTime,
  valueText,
  wrap
} from './figureFrame.js'
import { TIME_AXES, instantText, timeTicks, zoneName } from './timeTicks.js'

/** CSS pixels between two rows of panels. */
const ROW_GAP = 96
/** CSS pixels under the bottom panels for their tick labels and axis title. */
const AXIS_ROOM = 72
/** A day in milliseconds: the width of a lone heatmap cell on a time axis. */
const DAY_MS = 86_400_000
/** A line of text's height, in multiples of its type size. */
const LINE_HEIGHT = 1.3
/** A character's mean width, in multiples of its type size. */
const CHAR_WIDTH = 0.62
/** CSS pixels the header's and the footer's text keep from the edges. */
const TEXT_MARGINS = 88
/** The lines a span's or a rule's label can stand on, at a panel's top. */
const MARK_LINES = 3
/** CSS pixels kept between two labels on one line. */
const MARK_GAP = 4
/** The share of a figure's width a panel's plot is estimated to take. */
const PLOT_SHARE = 0.55
/** The lines a point's label may move out from its first place (common.LABEL_MOVES). */
const LABEL_MOVES = 2
/** The line of a label that is not drawn. */
const DROPPED = -1
/** CSS pixels between a mark and its label's first line: 4 points. */
const LABEL_OFFSET = 16 / 3
/** CSS pixels two labels' line boxes may share upright. */
const LABEL_SLACK = 1.0
/** The share of a panel's height its plot is estimated to take. */
const PLOT_HEIGHT_SHARE = 0.7

/** Type sizes in CSS pixels, the app's (theme.py's Type). */
export const TYPE = Object.freeze({ title: 15, subtitle: 13, base: 13, small: 11 })

/** The sizes a figure is laid out at, in CSS pixels (theme.py's Layout). */
export const LAYOUT = Object.freeze({
  width: 768,
  panel: 250,
  header: 64,
  note: 18,
  tableRow: 22
})

/** A heatmap cell's hover: its x, its y and its value. */
const HEATMAP_HOVER = 'x: %{x}<br>y: %{y}<br>z: %{customdata}<extra></extra>'

/**
 * A heatmap cell's hover with a time axis: the time as the cell's text
 * writes it, in the axis' zone, by the axis (`x`, `y` or both).
 */
const HEATMAP_TIME_HOVER = {
  x: 'x: %{text}<br>y: %{y}<br>z: %{customdata}<extra></extra>',
  y: 'x: %{x}<br>y: %{text}<br>z: %{customdata}<extra></extra>',
  xy: 'x: %{text}<br>z: %{customdata}<extra></extra>'
}

/** The note for a panel that asked to be rasterised, which this draws as marks. */
const RASTER_NOTE =
  "{where} asks to be rasterised, which needs the [big] extra's datashader path; " +
  'this version has none and draws it as marks.'

// --- colours -----------------------------------------------------------------

const channels = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
const hexOf = (rgb) =>
  '#' +
  rgb
    .map((c) =>
      Math.round(Math.min(255, Math.max(0, c)))
        .toString(16)
        .padStart(2, '0')
    )
    .join('')

/** A colour at `alpha`, as plotly takes it. */
export function rgba(colour, alpha) {
  const [r, g, b] = channels(colour)
  return `rgba(${r},${g},${b},${alpha})`
}

/** A colour at `alpha` over `ground`, as one opaque colour. */
const blend = (colour, ground, alpha) => {
  const c = channels(colour)
  const g = channels(ground)
  return hexOf(c.map((v, i) => g[i] + (v - g[i]) * alpha))
}

/** The colour at `at` in [0, 1] along `stops`, linear in sRGB between two. */
function interpolate(stops, at) {
  const share = Math.min(1, Math.max(0, at))
  if (stops.length === 1) return stops[0]
  const position = share * (stops.length - 1)
  const low = Math.min(Math.floor(position), stops.length - 2)
  const t = position - low
  const a = channels(stops[low])
  const b = channels(stops[low + 1])
  return hexOf(a.map((v, i) => v + (b[i] - v) * t))
}

/** A colour token's value in `theme` (theme.py's Theme.token). */
export function token(theme, name) {
  if (name.startsWith('series.')) {
    const index = Number(name.slice(7)) - 1
    return theme.categorical[index % theme.categorical.length]
  }
  if (name === 'diverging.low') return theme.diverging[0]
  if (name === 'diverging.high') return theme.diverging.at(-1)
  if (name === 'event') return theme.info
  if (name === 'gap') return theme.muted
  if (['accent', 'text', 'muted', 'success', 'warning', 'error', 'info'].includes(name)) {
    return theme[name]
  }
  throw new Error(`no colour token ${name}`)
}

const palette = (theme, name) => theme[name]

// --- the spec's axes ---------------------------------------------------------

const CATEGORY_AXES = new Set(['bars.x', 'box.x', 'strip.y'])

/** What a plotted panel's axis draws: time, number or category (spec.axis_kind). */
export function axisKind(fig, panel, axis) {
  if (CATEGORY_AXES.has(`${panel.primitive}.${axis}`)) return 'category'
  const column = panel.encodings[axis]
  if (typeof column !== 'string') return 'number'
  const kind = fig.data.get(column).kind
  return kind === 'time' || kind === 'number' ? kind : 'category'
}

const isTime = (fig, panel, axis) => {
  const column = panel.encodings[axis]
  return typeof column === 'string' && fig.data.get(column).kind === 'time'
}

// --- groups and their colours --------------------------------------------------

function grouping(fig, panel) {
  const { encodings } = panel
  if (panel.primitive === 'series' && typeof encodings.y !== 'string') return [...encodings.y]
  let column = null
  if (['series', 'sticks', 'bars', 'box'].includes(panel.primitive)) column = encodings.group
  else if (panel.primitive === 'scatter') {
    const colour = encodings.colour
    if (colour && fig.data.get(colour).kind !== 'number') column = colour
  }
  if (!column) return []
  return ordered(fig.data.get(column), rowsOf(fig, panel)).map(label)
}

function display(fig, panel) {
  const { encodings } = panel
  if (panel.primitive === 'series' && typeof encodings.y !== 'string') {
    return { ...panel.options.names }
  }
  if (!encodings.name) return {}
  const groups = fig.data.get(encodings[panel.primitive === 'scatter' ? 'colour' : 'group'])
  const names = fig.data.get(encodings.name)
  const out = {}
  for (const i of rowsOf(fig, panel)) {
    const g = groups.values[i]
    const n = names.values[i]
    if (missing(g) || missing(n)) continue
    const key = label(g)
    if (!(key in out)) out[key] = String(n)
  }
  return out
}

/** Each group's display name across a figure: the first panel's that gives one. */
function displayNames(fig) {
  const names = {}
  for (const panel of fig.panels) {
    for (const [group, text] of Object.entries(display(fig, panel))) {
      if (!(group in names)) names[group] = text
    }
  }
  return names
}

/**
 * Each group's colour and display name across a figure: the colour a panel's
 * `colours` option names for it, else the next categorical colour, in the
 * order the groups first appear (common.colours). `fig.names` (a facet's
 * names, `faceted`) wins over the frame's.
 */
export function colours(fig, theme) {
  const named = {}
  const order = []
  for (const panel of fig.panels) {
    const tokens = panel.options.colours ?? {}
    for (const group of grouping(fig, panel)) {
      if (!order.includes(group)) order.push(group)
      if (group in tokens && !(group in named)) named[group] = token(theme, tokens[group])
    }
  }
  const names = { ...displayNames(fig), ...(fig.names ?? {}) }
  const groups = {}
  let index = 0
  for (const group of order) {
    if (group in named) groups[group] = named[group]
    else groups[group] = theme.categorical[index++ % theme.categorical.length]
  }
  const single = theme.categorical[0]
  return {
    groups,
    names,
    single,
    of: (group) => (group == null ? single : groups[group]),
    name: (group) => names[group] ?? group
  }
}

// --- small helpers -----------------------------------------------------------

/** The [start, stop) of every run of true. */
function runs(mask) {
  const out = []
  let start = null
  mask.forEach((on, i) => {
    if (on && start === null) start = i
    if (!on && start !== null) {
      out.push([start, i])
      start = null
    }
  })
  if (start !== null) out.push([start, mask.length])
  return out
}

/** Where a value stands alone between gaps. */
const isolated = (values) =>
  values.map(
    (v, i) =>
      Number.isFinite(v) && !Number.isFinite(values[i - 1]) && !Number.isFinite(values[i + 1])
  )

/** The positions of the `n` largest finite values, largest first, ties in order. */
function top(values, n) {
  if (n <= 0) return []
  return values
    .map((v, i) => [v, i])
    .filter(([v]) => Number.isFinite(v))
    .sort((a, b) => b[0] - a[0] || a[1] - b[1])
    .slice(0, n)
    .map(([, i]) => i)
}

/** Floats as plotly takes them, a gap null. */
const values = (array) => array.map((v) => (Number.isFinite(v) ? v : null))

/** The least and the most of numbers, without spreading a long array. */
function extent(array) {
  let low = Infinity
  let high = -Infinity
  for (const v of array) {
    if (v < low) low = v
    if (v > high) high = v
  }
  return [low, high]
}

/** The width a text is estimated to take at type of `size`, in CSS pixels (common.text_width). */
const textWidth = (text, size) => [...text].length * size * CHAR_WIDTH

/**
 * How far a label on `line` stands from its mark, in CSS pixels up (down
 * when negative), and the edge of its text there (common.label_shift). Line
 * 0 stands LABEL_OFFSET above its mark; each further line a line's height
 * further out: up, or for a label that moves `down` below its mark.
 */
function labelShift(line, down) {
  const height = TYPE.small * LINE_HEIGHT
  if (!down || line === 0) return [LABEL_OFFSET + line * height, 'bottom']
  return [-(LABEL_OFFSET + (line - 1) * height), 'top']
}

/** A label's estimated box, [left, right, bottom, top] in CSS pixels (common._label_box). */
function labelBox(centre, half, tip, line, down) {
  const height = TYPE.small * LINE_HEIGHT
  const [shift, edge] = labelShift(line, down)
  const bottom = edge === 'bottom' ? tip + shift : tip + shift - height
  return [centre - half, centre + half, bottom, bottom + height]
}

/** Whether two label boxes print over one another, or stand too close side by side. */
const overlap = (a, b) =>
  a[0] < b[1] + MARK_GAP &&
  b[0] < a[1] + MARK_GAP &&
  a[2] < b[3] - LABEL_SLACK &&
  b[2] < a[3] - LABEL_SLACK

/** A stable sort of rows by a column, missing values last (pandas' sort_values). */
function sortRows(column, rows) {
  const key = (i) => {
    const v = column.values[i]
    if (missing(v)) return NaN
    return column.kind === 'time' ? v.ms : v
  }
  return rows
    .map((i, at) => [i, key(i), at])
    .sort((a, b) => {
      const an = Number.isNaN(a[1])
      const bn = Number.isNaN(b[1])
      if (an || bn) return an === bn ? a[2] - b[2] : an ? 1 : -1
      return a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : a[2] - b[2]
    })
    .map(([i]) => i)
}

// --- marker sizes and colour scales -------------------------------------------

function diameters(array, peak, theme) {
  const { sizeMin, sizeMax } = theme.marks
  return array.map((v) => Math.max(sizeMin, sizeMax * Math.sqrt(v / peak)))
}

/** Marker diameters, each marker's area in proportion to its value (common.sizes). */
function sizes(array, theme) {
  const positive = array.filter((v) => Number.isFinite(v) && v > 0)
  const peak = Math.max(...positive)
  return array.map((v) =>
    Number.isFinite(v) && v > 0 ? diameters([v], peak, theme)[0] : theme.marks.sizeMin
  )
}

/** The largest of 1, 2 and 5 times a power of ten at or under `value`. */
function roundUnder(value) {
  const power = 10 ** Math.floor(Math.log10(value))
  for (const multiple of [5, 2, 1])
    if (multiple * power <= value * (1 + 1e-9)) return multiple * power
  return power / 2
}

/** The size legend: up to three round values, each with its diameter (common.size_legend). */
function sizeLegend(array, theme) {
  const positive = array.filter((v) => Number.isFinite(v) && v > 0)
  if (!positive.length) return []
  const peak = Math.max(...positive)
  const most = roundUnder(peak)
  const out = []
  for (const share of [1, 4, 16]) {
    const value = roundUnder(most / share)
    const diameter = diameters([value], peak, theme)[0]
    if (diameter > theme.marks.sizeMin) out.push([value, diameter])
  }
  return out
}

/** Ticks of a log scale from `low` to `high` (log10) (common._log_ticks). */
function logTicks(low, high) {
  const decades = Math.floor(high + 1e-9) - Math.ceil(low - 1e-9) + 1
  const multiples = decades >= 2 ? [1] : [1, 2, 5]
  const ticks = []
  for (let k = Math.floor(low) - 1; k < Math.ceil(high) + 1; k++) {
    for (const m of multiples) {
      const at = k + Math.log10(m)
      if (at >= low - 1e-9 && at <= high + 1e-9) ticks.push([at, powerText(m * 10 ** k)])
    }
  }
  return ticks
}

/** A number's colour as a panel's colour axis says (common.colour_scale). */
function colourScale(array, panel, theme, paletteName = 'sequential') {
  const axis = panel.axes.colour
  const log = axis.scale === 'log'
  const scaled = log ? onScale(array, 'log').map(Math.log10) : array
  const finite = scaled.filter(Number.isFinite)
  let low
  let high
  if (axis.range) {
    ;[low, high] = axis.range.map((end) => (log ? Math.log10(end) : end))
  } else if (paletteName === 'diverging') {
    let centre = panel.options.centre
    if (centre == null) centre = log ? 1 : 0
    if (log && centre <= 0) centre = 1
    const middle = log ? Math.log10(centre) : centre
    const reach = (finite.length ? Math.max(...finite.map((v) => Math.abs(v - middle))) : 0) || 1
    low = middle - reach
    high = middle + reach
  } else if (finite.length) {
    low = Math.min(...finite)
    high = Math.max(...finite)
  } else {
    low = 0
    high = 1
  }
  if (!(high > low)) {
    low -= 0.5
    high += 0.5
  }
  const stops = palette(theme, paletteName)
  return {
    values: scaled,
    low,
    high,
    stops,
    ticks: log ? logTicks(low, high) : [],
    title: axis.label,
    colour: (v) => (Number.isFinite(v) ? interpolate(stops, (v - low) / (high - low)) : null)
  }
}

const colourscale = (stops) =>
  stops.length === 1
    ? [
        [0, stops[0]],
        [1, stops[0]]
      ]
    : stops.map((c, i) => [i / (stops.length - 1), c])

// --- what a primitive draws, from the frame --------------------------------------

/** A series panel's lines: one per column of a list of y, else per group, else one. */
function lines(fig, panel) {
  const { encodings } = panel
  const x = fig.data.get(encodings.x)
  const scale = panel.axes.y.scale
  const rows = sortRows(x, rowsOf(fig, panel))
  const line = (group, mine) => ({
    group,
    rows: mine,
    x,
    y: onScale(numbers(fig.data.get(encodings.y), mine), scale),
    lo: encodings.lo ? onScale(numbers(fig.data.get(encodings.lo), mine), scale) : null,
    hi: encodings.hi ? onScale(numbers(fig.data.get(encodings.hi), mine), scale) : null
  })
  if (typeof encodings.y !== 'string') {
    return encodings.y.map((name) => ({
      group: name,
      rows,
      x,
      y: onScale(numbers(fig.data.get(name), rows), scale),
      lo: null,
      hi: null
    }))
  }
  if (encodings.group) {
    const column = fig.data.get(encodings.group)
    return ordered(column, rows).map((value) => {
      const name = label(value)
      const mine = rows.filter(
        (i) => !missing(column.values[i]) && label(column.values[i]) === name
      )
      return line(name, mine)
    })
  }
  return [line(null, rows)]
}

/** A heatmap's cells (common.grid). */
function grid(fig, panel) {
  const rows = rowsOf(fig, panel)
  const axisValues = (name, scale) => {
    const column = fig.data.get(panel.encodings[name])
    if (column.kind === 'time' || column.kind === 'number') {
      const seen = new Map()
      for (const i of rows) {
        const v = column.values[i]
        if (missing(v)) continue
        const key = column.kind === 'time' ? v.ms : v
        if (scale === 'log' && !(key > 0)) continue
        if (!seen.has(key)) seen.set(key, v)
      }
      const keys = [...seen.keys()].sort((a, b) => a - b)
      const index = new Map(keys.map((k, i) => [k, i]))
      const at = rows.map((i) => {
        const v = column.values[i]
        if (missing(v)) return -1
        return index.get(column.kind === 'time' ? v.ms : v) ?? -1
      })
      return { values: keys.map((k) => seen.get(k)), at, column }
    }
    const distinct = ordered(column, rows)
    const index = new Map(distinct.map((v, i) => [v, i]))
    return { values: distinct, at: rows.map((i) => index.get(column.values[i]) ?? -1), column }
  }
  const xs = axisValues('x', panel.axes.x.scale)
  const ys = axisValues('y', panel.axes.y.scale)
  const cell = numbers(fig.data.get(panel.encodings.value), rows)
  const grid = ys.values.map(() => xs.values.map(() => NaN))
  const gaps = ys.values.map(() => xs.values.map(() => false))
  const flagged = panel.encodings.gap ? flags(fig.data.get(panel.encodings.gap), rows) : null
  rows.forEach((_, k) => {
    const xi = xs.at[k]
    const yi = ys.at[k]
    if (xi < 0 || yi < 0) return
    grid[yi][xi] = cell[k]
    if (flagged?.[k]) gaps[yi][xi] = true
  })
  gaps.forEach((line, yi) =>
    line.forEach((gap, xi) => {
      if (gap) grid[yi][xi] = NaN
    })
  )
  return { xs, ys, values: grid, gaps }
}

/** Where a categorical panel's marks stand (common.places). */
function places(fig, panel, theme) {
  const rows = rowsOf(fig, panel)
  const categories = ordered(fig.data.get(panel.encodings.x), rows).map(label)
  const group = panel.encodings.group
  const groups = group ? ordered(fig.data.get(group), rows).map(label) : [null]
  const total = theme.marks.barWidth
  if (panel.options.stack || groups.length === 1) {
    return { categories, groups, offsets: groups.map(() => 0), width: total }
  }
  const width = total / groups.length
  const offsets = groups.map((_, i) => (i - (groups.length - 1) / 2) * width)
  return { categories, groups, offsets, width }
}

function rowsInGroup(fig, panel, rows, group) {
  const column = panel.encodings.group
  if (group === null || !column) return rows
  const values = fig.data.get(column).values
  return rows.filter((i) => !missing(values[i]) && label(values[i]) === group)
}

/** Every bar, stacked or side by side, with its interval (common.bars). */
function bars(fig, panel, theme) {
  const place = places(fig, panel, theme)
  const rows = rowsOf(fig, panel)
  const x = fig.data.get(panel.encodings.x)
  const up = place.categories.map(() => 0)
  const down = place.categories.map(() => 0)
  const out = []
  place.groups.forEach((group, g) => {
    const mine = rowsInGroup(fig, panel, rows, group)
    const byCategory = new Map(mine.map((i, k) => [label(x.values[i]), k]))
    const heights = numbers(fig.data.get(panel.encodings.y), mine)
    const lo = panel.encodings.lo ? numbers(fig.data.get(panel.encodings.lo), mine) : null
    const hi = panel.encodings.hi ? numbers(fig.data.get(panel.encodings.hi), mine) : null
    place.categories.forEach((category, c) => {
      if (!byCategory.has(category)) return
      const k = byCategory.get(category)
      const height = heights[k]
      if (!Number.isFinite(height)) return
      let bottom = 0
      if (panel.options.stack) {
        if (height >= 0) {
          bottom = up[c]
          up[c] += height
        } else {
          bottom = down[c]
          down[c] += height
        }
      }
      out.push({
        group,
        category,
        position: c + place.offsets[g],
        bottom,
        height,
        lo: lo ? lo[k] : NaN,
        hi: hi ? hi[k] : NaN
      })
    })
  })
  return [place, out]
}

const BOX_STATS = ['q1', 'median', 'q3', 'lo', 'hi']

/** Every box with its statistics; one missing any of the five is not drawn (common.boxes). */
function boxes(fig, panel, theme) {
  const place = places(fig, panel, theme)
  const rows = rowsOf(fig, panel)
  const x = fig.data.get(panel.encodings.x)
  const out = []
  place.groups.forEach((group, g) => {
    const mine = rowsInGroup(fig, panel, rows, group)
    const stats = Object.fromEntries(
      BOX_STATS.map((name) => [name, numbers(fig.data.get(panel.encodings[name]), mine)])
    )
    const mean = panel.encodings.mean ? numbers(fig.data.get(panel.encodings.mean), mine) : null
    const hollow = panel.encodings.hollow
      ? flags(fig.data.get(panel.encodings.hollow), mine)
      : mine.map(() => false)
    const byCategory = new Map(mine.map((i, k) => [label(x.values[i]), k]))
    place.categories.forEach((category, c) => {
      if (!byCategory.has(category)) return
      const k = byCategory.get(category)
      const box = Object.fromEntries(BOX_STATS.map((name) => [name, stats[name][k]]))
      if (!Object.values(box).every(Number.isFinite)) return
      out.push({
        group,
        category,
        position: c + place.offsets[g],
        ...box,
        mean: mean ? mean[k] : NaN,
        hollow: hollow[k]
      })
    })
  })
  return [place, out]
}

/** Each row's hover text, null without one. */
function hovers(fig, panel, rows) {
  const column = panel.encodings.hover
  if (!column) return rows.map(() => null)
  const values = fig.data.get(column).values
  return rows.map((i) => (missing(values[i]) ? null : String(values[i])))
}

/** The points a scatter or sticks panel labels: the top_n largest (common.labelled). */
function labelled(fig, panel) {
  const n = panel.options.top_n ?? 0
  const { encodings } = panel
  if (!n || !encodings.label) return []
  const rows = rowsOf(fig, panel)
  const x = onScale(numbers(fig.data.get(encodings.x), rows), panel.axes.x.scale)
  const y = onScale(numbers(fig.data.get(encodings.y), rows), panel.axes.y.scale)
  let by
  if (encodings.size) by = numbers(fig.data.get(encodings.size), rows)
  else if (panel.primitive === 'sticks') by = y.map(Math.abs)
  else by = [...y]
  by = by.map((v, k) => (Number.isFinite(x[k]) && Number.isFinite(y[k]) ? v : NaN))
  const texts = fig.data.get(encodings.label).values
  const hover = hovers(fig, panel, rows)
  return top(by, n)
    .filter((k) => !missing(texts[rows[k]]))
    .map((k) => ({ x: x[k], y: y[k], text: label(texts[rows[k]]), hover: hover[k] }))
}

/** A table's cells as text (common.table). */
function tableOf(fig, panel) {
  const rows = rowsOf(fig, panel)
  const limit = panel.options.max_rows || 0
  const shown = limit ? rows.slice(0, limit) : rows
  const columns = panel.encodings.columns
  const headers = panel.options.headers ?? {}
  const formats = panel.options.formats ?? {}
  const cells = columns.map((name) => cellsOf(fig.data.get(name), shown, formats[name]))
  return {
    headers: columns.map((name) => headers[name] ?? name),
    rows: shown.map((_, r) => cells.map((column) => column[r])),
    numeric: columns.map((name) => fig.data.get(name).kind === 'number'),
    total: rows.length,
    marked: panel.encodings.mark
      ? flags(fig.data.get(panel.encodings.mark), shown)
      : shown.map(() => false)
  }
}

function cellsOf(column, rows, spec) {
  if (column.kind === 'time') {
    const seconds = rows.some((i) => column.values[i] && hasSeconds(column.values[i]))
    return rows.map((i) => (column.values[i] ? timeText(column.values[i], seconds) : ''))
  }
  return rows.map((i) => {
    const value = column.values[i]
    if (missing(value)) return ''
    if (column.kind === 'boolean') return value ? 'yes' : 'no'
    if (column.kind === 'number') {
      const format = spec || (column.integer ? 'd' : 'g')
      return formatNumber(value, format)
    }
    return String(value)
  })
}

// --- notes and layout ------------------------------------------------------------

const whereLabel = (index, panel) => `Panel ${index + 1}` + (panel.title ? ` (${panel.title})` : '')

/** What the figure prints under it (common.notes). */
export function notes(fig) {
  const out = [...fig.notes]
  fig.panels.forEach((panel, index) => {
    const where = whereLabel(index, panel)
    if (panel.options.mode === 'raster') out.push(RASTER_NOTE.replace('{where}', where))
    if (panel.primitive === 'table') {
      const limit = panel.options.max_rows || 0
      const total = rowsOf(fig, panel).length
      if (limit && total > limit) out.push(`${where} shows the first ${limit} of ${total} rows.`)
      if (tableOf(fig, panel).marked.some(Boolean)) {
        out.push(`${where} shades the rows ${panel.options.mark_label}.`)
      }
    }
  })
  return out
}

const wrapped = (text, size) =>
  wrap(text, Math.max(20, Math.floor((LAYOUT.width - TEXT_MARGINS) / (size * CHAR_WIDTH))))

const noteLines = (fig) => notes(fig).flatMap((note) => wrapped(note, TYPE.small))

/** Where each panel goes and each row's height in CSS pixels (common.arrange). */
export function arrange(fig) {
  const columns = Math.min(fig.columns, fig.panels.length)
  const rows = Math.ceil(fig.panels.length / columns)
  const cells = fig.panels.map((_, i) => [Math.floor(i / columns), i % columns])
  const heights = Array(rows).fill(0)
  fig.panels.forEach((panel, i) => {
    let height = LAYOUT.panel
    if (panel.primitive === 'table') {
      let shown = rowsOf(fig, panel).length
      const limit = panel.options.max_rows || 0
      if (limit) shown = Math.min(shown, limit)
      height = LAYOUT.tableRow * (shown + 1) + (panel.title ? 32 : 12)
    }
    heights[cells[i][0]] = Math.max(heights[cells[i][0]], height)
  })
  const footer = LAYOUT.note * noteLines(fig).length
  return { cells, rows, columns, heights, footer: footer + (footer ? 8 : 0) }
}

// --- the drawing ---------------------------------------------------------------

/**
 * A figure drawn: `{ data, layout, title, subtitle, height }`, the plotly.js
 * traces, the layout without a height, the title and the subtitle as plotly
 * draws them (escaped, the subtitle wrapped in lines), and the height in CSS
 * pixels the package would draw it at, for a host that does not size it
 * otherwise. `fig` is a
 * document read by `readFigure`, faceted or not (`faceted`).
 */
export function drawFigure(fig, theme) {
  return new Drawing(fig, theme).draw()
}

class Drawing {
  constructor(fig, theme) {
    this.fig = fig
    this.theme = theme
    this.colours = colours(fig, theme)
    this.kinds = kinds(fig)
    this.shown = new Set()
    this.colourbars = 0
    this.traces = []
    this.shapes = []
    this.annotations = []
    this.axes = {}
    // Each time axis drawn, by its name: its zone, its length in CSS pixels
    // and the instants (milliseconds) its marks reach, for its ticks.
    this.times = new Map()
  }

  draw() {
    const { fig } = this
    this.subtitle = fig.subtitle ? wrapped(fig.subtitle, TYPE.subtitle) : []
    const arrangement = arrange(fig)
    this.subplots(arrangement)
    fig.panels.forEach((panel, i) => {
      this.panel(panel, this.cells[i])
      if (panel.title) this.title(panel, this.cells[i])
    })
    this.tickTimeAxes()
    const notes = noteLines(fig)
    const plots = arrangement.heights.reduce((a, b) => a + b, 0)
    const bottom = AXIS_ROOM + (notes.length ? arrangement.footer : 0)
    if (notes.length) {
      this.annotations.push({
        text: notes.map(escape).join('<br>'),
        xref: 'paper',
        yref: 'paper',
        x: 0,
        y: 0,
        xanchor: 'left',
        yanchor: 'top',
        yshift: -AXIS_ROOM + 8,
        align: 'left',
        showarrow: false,
        font: { size: TYPE.small, color: this.theme.muted }
      })
    }
    const layout = {
      ...this.axes,
      shapes: this.shapes,
      annotations: this.annotations,
      plot_bgcolor: this.theme.plot,
      font: { size: TYPE.base, color: this.theme.text },
      colorway: [...this.theme.categorical],
      margin: { t: 0, b: Math.round(bottom), l: 64, r: 24 },
      legend: {
        font: { size: TYPE.small, color: this.theme.text },
        bgcolor: 'transparent',
        x: 1.02 + (this.colourbars ? 0.1 : 0),
        xanchor: 'left',
        y: 1,
        yanchor: 'top'
      },
      barmode: 'overlay',
      boxmode: 'overlay'
    }
    if (this.times.size) {
      layout.meta = {
        [TIME_AXES]: Object.fromEntries([...this.times].map(([name, t]) => [name, t.zone]))
      }
    }
    // BaseChartPlotly reads the first axes' autorange; a figure of tables
    // alone has none to draw.
    if (!layout.xaxis) layout.xaxis = { visible: false, autorange: true }
    if (!layout.yaxis) layout.yaxis = { visible: false, autorange: true }
    const header = this.subtitle.length
      ? LAYOUT.header + (this.subtitle.length - 1) * TYPE.subtitle * LINE_HEIGHT
      : LAYOUT.header - TYPE.subtitle - 6
    layout.margin.t = Math.round(header + 40)
    return {
      data: this.traces,
      layout,
      title: escape(fig.title),
      subtitle: this.subtitle.map(escape).join('<br>'),
      // As the package sizes it: the header, the plots, the notes, and the
      // room under the plots, which holds the notes again.
      height: Math.round(header + plots + arrangement.footer + bottom)
    }
  }

  // --- time axes --------------------------------------------------------------

  /**
   * Note that a panel's time `axis` draws a mark at each of `instants`
   * (milliseconds; a gap null), for its ticks.
   */
  reach(panel, cell, axis, instants) {
    const name = axis === 'x' ? `xaxis${cell.xref.slice(1)}` : `yaxis${cell.yref.slice(1)}`
    if (!this.times.has(name)) {
      const length = axis === 'x' ? LAYOUT.width / this.arrangement.columns : LAYOUT.panel
      const zone = zoneName(this.fig.data.get(panel.encodings[axis]).tz)
      this.times.set(name, { zone, length, reach: [] })
    }
    const reach = this.times.get(name).reach
    for (const ms of instants) if (Number.isFinite(ms)) reach.push(ms)
  }

  /**
   * Each time axis' ticks over its full range, the range every panel sharing
   * it reaches, by the package's rule (timeTicks.js).
   */
  tickTimeAxes() {
    const shareX = (name) => this.fig.shareX && name.startsWith('x')
    const shared = [...this.times].filter(([name]) => shareX(name)).flatMap(([, t]) => t.reach)
    for (const [name, { zone, length, reach }] of this.times) {
      const all = shared.length && shareX(name) ? shared : reach
      if (!all.length) continue
      const [low, high] = extent(all)
      const ticks = timeTicks(low, high, zone, length)
      Object.assign(this.axes[name], {
        tickmode: 'array',
        tickvals: ticks.map((t) => instantText(t.at)),
        ticktext: ticks.map((t) => t.label)
      })
    }
  }

  // --- the grid ---------------------------------------------------------------

  subplots(arrangement) {
    this.arrangement = arrangement
    const { rows, columns, heights } = arrangement
    const plots = heights.reduce((a, b) => a + b, 0)
    const vertical =
      rows > 1 ? Math.min(ROW_GAP / (plots + ROW_GAP * (rows - 1)), 0.9 / (rows - 1)) : 0
    const horizontal = this.columnGap(arrangement)
    const width = (1 - horizontal * (columns - 1)) / columns
    const share = 1 - vertical * (rows - 1)
    const tops = []
    let top = 1
    for (let r = 0; r < rows; r++) {
      const height = (share * heights[r]) / plots
      tops.push([top - height, top])
      top -= height + vertical
    }
    let n = 0
    this.cells = this.fig.panels.map((panel, i) => {
      const [row, column] = arrangement.cells[i]
      const x = [column * (width + horizontal), column * (width + horizontal) + width]
      const y = [Math.max(0, tops[row][0]), Math.min(1, tops[row][1])]
      if (panel.primitive === 'table') return { row, column, x, y, table: true }
      n += 1
      const suffix = n === 1 ? '' : String(n)
      const cell = { row, column, x, y, xref: `x${suffix}`, yref: `y${suffix}` }
      this.axes[`xaxis${suffix}`] = { ...this.axisStyle(), anchor: cell.yref, domain: x }
      this.axes[`yaxis${suffix}`] = { ...this.axisStyle(), anchor: cell.xref, domain: y }
      return cell
    })
    if (this.fig.shareX) this.shareX(rows)
  }

  /** Every plotted panel's x shares one range, as make_subplots' shared_xaxes='all'. */
  shareX(rows) {
    const plotted = this.cells.filter((c) => !c.table)
    const order = [...plotted].sort((a, b) => b.row - a.row || a.column - b.column)
    const first = order[0]
    if (!first) return
    for (const cell of order.slice(1)) {
      const axis = this.xaxis(cell)
      axis.matches = first.xref
      if (cell.row < rows - 1) axis.showticklabels = false
    }
  }

  axisStyle() {
    const { theme } = this
    return {
      showgrid: true,
      gridcolor: theme.grid,
      linecolor: theme.axis,
      showline: true,
      zeroline: false,
      tickcolor: theme.axis,
      tickfont: { size: TYPE.small, color: theme.text },
      title: { font: { size: TYPE.small, color: theme.text } }
    }
  }

  columnGap(arrangement) {
    if (arrangement.columns === 1) return 0.02
    let room = 72
    this.fig.panels.forEach((panel, i) => {
      const [, column] = arrangement.cells[i]
      if (column + 1 < arrangement.columns && this.hasColourBar(panel)) room += 64
      if (column > 0) {
        const longest = Math.max(0, ...this.yCategories(panel).map((v) => label(v).length))
        room = Math.max(room, 72 + longest * TYPE.small * 0.6)
      }
    })
    return Math.min(room / LAYOUT.width, 0.4)
  }

  hasColourBar(panel) {
    if (panel.primitive === 'heatmap') return true
    if (panel.primitive === 'strip') return 'value' in panel.encodings
    const colour = panel.encodings.colour
    return panel.primitive === 'scatter' && colour != null && this.kinds.get(colour) === 'number'
  }

  yCategories(panel) {
    const y = panel.encodings.y
    if (!['strip', 'heatmap'].includes(panel.primitive) || typeof y !== 'string') return []
    if (panel.primitive === 'heatmap' && ['time', 'number'].includes(this.kinds.get(y))) return []
    return ordered(this.fig.data.get(y), rowsOf(this.fig, panel))
  }

  xaxis(cell) {
    return this.axes[`xaxis${cell.xref.slice(1)}`]
  }

  yaxis(cell) {
    return this.axes[`yaxis${cell.yref.slice(1)}`]
  }

  // --- a panel ------------------------------------------------------------------

  title(panel, cell) {
    this.annotations.push({
      text: escape(panel.title),
      xref: 'paper',
      yref: 'paper',
      x: cell.x[0],
      y: cell.y[1],
      xanchor: 'left',
      yanchor: 'bottom',
      yshift: 4,
      showarrow: false,
      font: { size: TYPE.base, color: this.theme.text }
    })
  }

  trace(trace, cell) {
    if (!cell.table) {
      trace.xaxis = cell.xref
      trace.yaxis = cell.yref
    }
    this.traces.push(trace)
  }

  panel(panel, cell) {
    if (panel.primitive === 'table') {
      this.table(panel, cell)
      return
    }
    this[panel.primitive](panel, cell)
    for (const name of ['x', 'y']) {
      const spec = panel.axes[name]
      const axis = name === 'x' ? this.xaxis(cell) : this.yaxis(cell)
      if (spec.label) axis.title = { ...axis.title, text: escape(spec.label) }
      const kind = axisKind(this.fig, panel, name)
      if (spec.scale === 'log') axis.type = 'log'
      else if (kind === 'time') {
        axis.type = 'date'
        this.reach(panel, cell, name, [])
      }
      if (spec.range && kind === 'number') {
        axis.range = spec.scale === 'log' ? spec.range.map(Math.log10) : [...spec.range]
      }
      if (axis.range === undefined && axis.autorange === undefined) axis.autorange = true
    }
    if (['series', 'strip', 'heatmap'].includes(panel.primitive)) this.spans(panel, cell)
  }

  /** The x of a column over rows, as plotly draws it: a time at its instant. */
  xs(column, rows) {
    if (column.kind === 'time') return rows.map((i) => column.values[i]?.instant ?? null)
    return values(numbers(column, rows))
  }

  named(group) {
    if (group == null) return { showlegend: false }
    return this.legend(`group:${group}`, this.colours.name(group), group)
  }

  legend(key, text, group) {
    const first = !this.shown.has(key)
    this.shown.add(key)
    return { name: escape(text), legendgroup: escape(group), showlegend: first }
  }

  /** A legend entry with no data of its own: shown once across the figure. */
  key(kind, text, marker, cell) {
    const key = `${kind}:${text}`
    if (this.shown.has(key)) return
    this.trace(
      {
        type: 'scatter',
        x: [null],
        y: [null],
        mode: 'markers',
        marker,
        hoverinfo: 'skip',
        ...this.legend(key, text, key)
      },
      cell
    )
  }

  // --- spans and rules ------------------------------------------------------------

  spans(panel, cell) {
    const { theme } = this
    const time = isTime(this.fig, panel, 'x')
    const place = (at) => (time ? instantOf(at) : Number(at))
    if (time) {
      const moments = [
        ...(panel.options.spans ?? []).flatMap((s) => [s.start, s.end]),
        ...(panel.options.rules ?? []).map((r) => r.at)
      ]
      this.reach(panel, cell, 'x', moments.map(msOf))
    }
    const marks = this.markPlaces(panel)
    const domain = `${cell.yref} domain`
    ;(panel.options.spans ?? []).forEach((span, index) => {
      const opacity = span.kind === 'gap' ? theme.marks.gapOpacity : theme.marks.spanOpacity
      const x0 = place(span.start)
      const x1 = place(span.end)
      this.shapes.push({
        type: 'rect',
        xref: cell.xref,
        yref: domain,
        x0,
        x1,
        y0: 0,
        y1: 1,
        fillcolor: rgba(token(theme, span.kind), opacity),
        line: { width: 0 },
        layer: 'below'
      })
      if (span.label) this.markLabel(cell, x0, span.label, marks.get(`span:${index}`))
    })
    ;(panel.options.rules ?? []).forEach((rule, index) => {
      const at = place(rule.at)
      this.shapes.push({
        type: 'line',
        xref: cell.xref,
        yref: domain,
        x0: at,
        x1: at,
        y0: 0,
        y1: 1,
        line: { color: theme.muted, width: theme.marks.rule },
        layer: 'above'
      })
      if (rule.label) this.markLabel(cell, at, rule.label, marks.get(`rule:${index}`))
    })
  }

  markLabel(cell, x, text, [line, anchor]) {
    const down = line * TYPE.small * LINE_HEIGHT
    this.annotations.push({
      text: escape(text),
      xref: cell.xref,
      yref: `${cell.yref} domain`,
      x,
      y: 1,
      xanchor: anchor,
      yanchor: 'top',
      ...(line ? { yshift: -down } : {}),
      showarrow: false,
      font: { size: TYPE.small, color: this.theme.muted }
    })
  }

  /** Each span's and rule's label's line and anchor (common._mark_places). */
  markPlaces(panel) {
    const at = (value) => (typeof value === 'string' ? parseInstant(value) : Number(value))
    let marks = [
      ...(panel.options.spans ?? []).map((s, i) => [at(s.start), s.label, `span:${i}`]),
      ...(panel.options.rules ?? []).map((r, i) => [at(r.at), r.label, `rule:${i}`])
    ]
    const places = new Map(marks.map(([, , key]) => [key, [0, 'left']]))
    if (panel.axes.x.scale === 'log') {
      marks = marks.filter(([x]) => x > 0).map(([x, text, key]) => [Math.log10(x), text, key])
    }
    const named = marks.filter(([, text]) => text).sort((a, b) => a[0] - b[0])
    if (!named.length) return places
    const [low, scale, plot] = this.xPixels(
      panel,
      marks.map(([x]) => x)
    )
    const drawn = named.map(([x, text, key]) => {
      const start = (x - low) * scale
      const width = textWidth(` ${text}`, TYPE.small)
      if (plot < start + width && width <= plot) return [start - width, start, 'right', key]
      return [start, start + width, 'left', key]
    })
    const ends = []
    for (const [left, right, anchor, key] of drawn) {
      let line = ends.findIndex((last) => left >= last)
      if (line < 0) {
        if (ends.length < MARK_LINES) {
          line = ends.length
          ends.push(-Infinity)
        } else {
          line = ends.reduce((best, end, i) => (end < ends[best] ? i : best), 0)
        }
      }
      ends[line] = right + MARK_GAP
      places.set(key, [line, anchor])
    }
    return places
  }

  /**
   * Where a panel's x axis is estimated to put a value, in CSS pixels from
   * the plot's left edge: the low end of `xExtent`, the pixels per unit, and
   * the plot's estimated width (common._x_pixels).
   */
  xPixels(panel, marks) {
    const [low, high] = this.xExtent(panel, marks)
    const plot = (LAYOUT.width * PLOT_SHARE) / Math.min(this.fig.columns, this.fig.panels.length)
    return [low, high > low ? plot / (high - low) : 0, plot]
  }

  /** The x range a panel is estimated to draw (common._x_extent). */
  xExtent(panel, marks) {
    const log = panel.axes.x.scale === 'log'
    const spec = panel.axes.x.range
    if (spec && !isTime(this.fig, panel, 'x')) {
      return log ? spec.map(Math.log10) : [...spec]
    }
    const shared = this.fig.shareX
      ? this.fig.panels.filter((p) => p.primitive !== 'table' && typeof p.encodings.x === 'string')
      : []
    const found = [...marks]
    for (const each of shared.length ? shared : [panel]) {
      const column = this.fig.data.get(each.encodings.x)
      let xs = numbers(column, rowsOf(this.fig, each)).filter(Number.isFinite)
      if (log && column.kind === 'number') xs = xs.filter((v) => v > 0).map(Math.log10)
      if (!xs.length || !['time', 'number'].includes(column.kind)) continue
      // A time is placed by its instant, in nanoseconds as the package counts.
      const scale = column.kind === 'time' ? 1e6 : 1
      found.push(Math.min(...xs) * scale, Math.max(...xs) * scale)
    }
    const low = Math.min(...found)
    const high = Math.max(...found)
    const pad = (high - low) / 20
    return [low - pad, high + pad]
  }

  colourbar(scale, cell) {
    const { theme } = this
    this.colourbars += 1
    const bar = {
      x: cell.x[1] + 0.01,
      xanchor: 'left',
      y: (cell.y[0] + cell.y[1]) / 2,
      yanchor: 'middle',
      len: cell.y[1] - cell.y[0],
      thickness: 12,
      outlinecolor: theme.axis,
      tickfont: { size: TYPE.small, color: theme.text }
    }
    if (scale.title) {
      bar.title = {
        text: escape(scale.title),
        font: { size: TYPE.small, color: theme.text },
        side: 'right'
      }
    }
    if (scale.ticks.length) {
      bar.tickvals = scale.ticks.map(([at]) => at)
      bar.ticktext = scale.ticks.map(([, text]) => text)
    }
    return {
      colorscale: colourscale(scale.stops),
      cmin: scale.low,
      cmax: scale.high,
      colorbar: bar
    }
  }

  // --- the primitives ---------------------------------------------------------------

  series(panel, cell) {
    const { theme } = this
    const markers = panel.options.markers
    const time = isTime(this.fig, panel, 'x')
    for (const line of lines(this.fig, panel)) {
      const colour = this.colours.of(line.group)
      const x = this.xs(line.x, line.rows)
      const group = line.group != null ? escape(line.group) : undefined
      // On a time axis the hover gives x as the time in its zone, and the
      // line's name beside it when it has one, as plotly's own hover does.
      const texts = time
        ? hoverTimes(
            line.rows.map((i) => line.x.values[i]),
            line.x.tz
          )
        : null
      const hover = (kept) =>
        texts
          ? {
              text: kept ? texts.filter((_, k) => kept[k]) : texts,
              hovertemplate: '(%{text}, %{y})' + (line.group != null ? '' : '<extra></extra>')
            }
          : {}
      if (time) this.reach(panel, cell, 'x', numbers(line.x, line.rows))
      if (line.lo) {
        const px = []
        const py = []
        const both = line.lo.map((v, k) => Number.isFinite(v) && Number.isFinite(line.hi[k]))
        for (const [start, stop] of runs(both)) {
          if (px.length) {
            px.push(null)
            py.push(null)
          }
          const part = x.slice(start, stop)
          px.push(...part, ...[...part].reverse())
          py.push(
            ...values(line.hi.slice(start, stop)),
            ...values(line.lo.slice(start, stop)).reverse()
          )
        }
        if (px.length) {
          this.trace(
            {
              type: 'scatter',
              x: px,
              y: py,
              mode: 'lines',
              fill: 'toself',
              fillcolor: rgba(colour, theme.marks.bandOpacity),
              line: { width: 0 },
              hoverinfo: 'skip',
              showlegend: false,
              legendgroup: group
            },
            cell
          )
        }
      }
      // What a click on a point says: the series' key and the time, as an
      // instant with its offset, so a host can focus the sample there. An x
      // that is not a time (an hour of day) names no sample: no time, no click.
      const key = line.group ?? panel.encodings.y
      const at = line.rows.map((i) => {
        const v = line.x.values[i]
        return [key, line.x.kind === 'time' ? (v?.iso ?? null) : null]
      })
      this.trace(
        {
          type: 'scatter',
          x,
          y: values(line.y),
          mode: markers ? 'lines+markers' : 'lines',
          line: { color: colour, width: theme.marks.line },
          marker: { size: theme.marks.marker, color: colour },
          connectgaps: false,
          customdata: at,
          ...hover(null),
          ...this.named(line.group)
        },
        cell
      )
      const alone = isolated(line.y)
      if (!markers && alone.some(Boolean)) {
        this.trace(
          {
            type: 'scatter',
            x: x.filter((_, k) => alone[k]),
            y: values(line.y.filter((_, k) => alone[k])),
            mode: 'markers',
            marker: { size: theme.marks.marker, color: colour },
            customdata: at.filter((_, k) => alone[k]),
            ...hover(alone),
            showlegend: false,
            legendgroup: group
          },
          cell
        )
      }
    }
  }

  strip(panel, cell) {
    const { theme, fig } = this
    const x = fig.data.get(panel.encodings.x)
    const y = fig.data.get(panel.encodings.y)
    const all = rowsOf(fig, panel)
    const rowNames = ordered(y, all).map(label)
    const width = panel.options.width != null ? duration(panel.options.width) : stripWidth(x, all)
    const rows = all.filter((i) => !missing(y.values[i]) && !missing(x.values[i]))
    let scale = null
    let tints
    if (panel.encodings.value) {
      const raw = numbers(fig.data.get(panel.encodings.value), rows)
      scale = colourScale(
        raw.map((v) => (Number.isFinite(v) && v > 0 ? v : NaN)),
        panel,
        theme
      )
      tints = scale.values.map(scale.colour)
    } else tints = rows.map(() => theme.categorical[0])
    const marked = panel.encodings.mark
      ? flags(fig.data.get(panel.encodings.mark), rows)
      : rows.map(() => false)
    const cells = rows.map((i, k) => ({
      row: rowNames.indexOf(label(y.values[i])),
      start: x.values[i].ms,
      end: x.values[i].ms + width,
      colour: tints[k],
      marked: marked[k]
    }))
    const names = rowNames.map(escape)
    const zone = x.tz
    if (cells.length) {
      this.reach(panel, cell, 'x', [...cells.map((c) => c.start), ...cells.map((c) => c.end)])
    }
    const drawn = cells.filter((c) => c.colour != null)
    if (drawn.length) {
      this.trace(
        {
          type: 'bar',
          orientation: 'h',
          y: drawn.map((c) => names[c.row]),
          x: drawn.map((c) => c.end - c.start),
          base: drawn.map((c) => instantText(c.start)),
          width: 0.8,
          marker: { color: drawn.map((c) => c.colour), line: { width: 0 } },
          showlegend: false,
          customdata: hoverTimes(
            drawn.map((c) => c.start),
            zone
          ),
          hovertemplate: '%{customdata}<br>%{y}<extra></extra>'
        },
        cell
      )
    }
    const flagged = cells.filter((c) => c.marked)
    if (flagged.length) {
      const text = panel.options.mark_label
      const centres = flagged.map((c) => c.start + (c.end - c.start) / 2)
      this.trace(
        {
          type: 'scatter',
          x: centres.map(instantText),
          y: flagged.map((c) => names[c.row]),
          mode: 'markers',
          customdata: hoverTimes(centres, zone),
          hovertemplate: '%{customdata}<br>%{y}',
          marker: {
            symbol: 'triangle-down',
            size: theme.marks.marker + 2,
            color: theme.warning,
            line: { color: theme.paper, width: 0.75 }
          },
          ...this.legend(`mark:${text}`, text, `mark:${text}`)
        },
        cell
      )
    }
    if (scale && scale.values.some(Number.isFinite)) {
      this.trace(
        {
          type: 'scatter',
          x: [null],
          y: [null],
          mode: 'markers',
          marker: { color: [scale.low], showscale: true, ...this.colourbar(scale, cell) },
          showlegend: false,
          hoverinfo: 'skip'
        },
        cell
      )
    }
    // The first row on top: the package reverses the axis, which
    // BaseChartPlotly's autorange would undo, so the rows go in reversed.
    Object.assign(this.yaxis(cell), {
      type: 'category',
      categoryorder: 'array',
      categoryarray: [...names].reverse(),
      showgrid: false
    })
    if (cells.length) {
      this.xaxis(cell).range = [
        instantText(extent(cells.map((c) => c.start))[0]),
        instantText(extent(cells.map((c) => c.end))[1])
      ]
    }
  }

  heatmap(panel, cell) {
    const { theme } = this
    const cells = grid(this.fig, panel)
    const scale = colourScale(cells.values.flat(), panel, theme, panel.options.palette)
    const width = cells.xs.values.length
    const z = cells.values.map((_, r) => scale.values.slice(r * width, (r + 1) * width))
    const x = this.gridAxis('x', cells.xs, panel, cell)
    const y = this.gridAxis('y', cells.ys, panel, cell)
    const place = this.place(panel, cells, x, y)
    const hover = this.gridHover(panel, cells, cell)
    if (scale.values.some(Number.isFinite)) {
      const bar = this.colourbar(scale, cell)
      this.trace(
        {
          type: 'heatmap',
          ...place,
          z: z.map(values),
          customdata: cells.values.map((line) => line.map(valueText)),
          ...hover,
          colorscale: bar.colorscale,
          zmin: bar.cmin,
          zmax: bar.cmax,
          colorbar: bar.colorbar,
          hoverongaps: false,
          showscale: true
        },
        cell
      )
    }
    if (cells.gaps.some((line) => line.some(Boolean))) {
      const gap = rgba(token(theme, 'gap'), theme.marks.gapCellOpacity)
      const text = panel.options.gap_label
      this.trace(
        {
          type: 'heatmap',
          ...place,
          z: cells.gaps.map((line) => line.map((g) => (g ? 1 : null))),
          colorscale: [
            [0, gap],
            [1, gap]
          ],
          zmin: 0,
          zmax: 1,
          showscale: false,
          hoverongaps: false,
          hovertemplate: `${escape(text)}<extra></extra>`
        },
        cell
      )
      this.key('gap', text, { symbol: 'square', size: 12, color: gap }, cell)
    }
    this.xaxis(cell).showgrid = false
    this.yaxis(cell).showgrid = false
  }

  /**
   * A heatmap's hover: a time axis' cells by their time in its zone, as each
   * cell's text; and the instants its cells reach, half a cell past the
   * centres at either end (common.edges), for its ticks.
   */
  gridHover(panel, cells, cell) {
    const texts = {}
    for (const [axis, found] of [
      ['x', cells.xs],
      ['y', cells.ys]
    ]) {
      if (axisKind(this.fig, panel, axis) !== 'time') continue
      texts[axis] = hoverTimes(found.values, found.column.tz).map((t) => t ?? '')
      const centres = found.values.map((v) => v.ms)
      if (!centres.length) continue
      let ends
      if (centres.length === 1) ends = [centres[0] - 0.5 * DAY_MS, centres[0] + 0.5 * DAY_MS]
      else {
        const first = centres[0] - ((centres[0] + centres[1]) / 2 - centres[0])
        const n = centres.length
        const last = centres[n - 1] + (centres[n - 1] - (centres[n - 2] + centres[n - 1]) / 2)
        ends = [first, last]
      }
      this.reach(panel, cell, axis, ends.map(Math.trunc))
    }
    const axes = Object.keys(texts)
    if (!axes.length) return { hovertemplate: HEATMAP_HOVER }
    const xs = texts.x ?? cells.xs.values.map(() => '')
    const ys = texts.y ?? cells.ys.values.map(() => '')
    let text
    if (axes.length === 2) text = ys.map((y) => xs.map((x) => `${x}<br>y: ${y}`))
    else if (texts.x) text = ys.map(() => [...xs])
    else text = ys.map((y) => xs.map(() => y))
    return { text, hovertemplate: HEATMAP_TIME_HOVER[axes.join('')] }
  }

  /** Where plotly.js draws a heatmap's cells; a lone cell by its centre and width. */
  place(panel, cells, x, y) {
    const place = { x, y }
    for (const [axis, found] of [
      ['x', cells.xs],
      ['y', cells.ys]
    ]) {
      const kind = axisKind(this.fig, panel, axis)
      if (found.values.length !== 1 || kind === 'category') continue
      let width = DAY_MS
      if (kind !== 'time') width = panel.axes[axis].scale === 'log' ? Number(found.values[0]) : 1
      const centre = place[axis][0]
      delete place[axis]
      place[`${axis}0`] = centre
      place[`d${axis}`] = width
    }
    return place
  }

  gridAxis(axis, found, panel, cell) {
    if (!found.values.length) return []
    const kind = axisKind(this.fig, panel, axis)
    if (kind === 'time') return found.values.map((v) => v.instant)
    if (kind === 'number') return values(found.values.map(Number))
    const names = found.values.map((v) => escape(label(v)))
    Object.assign(axis === 'x' ? this.xaxis(cell) : this.yaxis(cell), {
      type: 'category',
      categoryorder: 'array',
      categoryarray: names
    })
    return names
  }

  scatter(panel, cell) {
    const { theme, fig } = this
    const { encodings } = panel
    const rows = rowsOf(fig, panel)
    const x = onScale(numbers(fig.data.get(encodings.x), rows), panel.axes.x.scale)
    const y = onScale(numbers(fig.data.get(encodings.y), rows), panel.axes.y.scale)
    let diameter = rows.map(() => theme.marks.marker)
    let legend = []
    if (encodings.size) {
      const sized = numbers(fig.data.get(encodings.size), rows)
      diameter = sizes(sized, theme)
      legend = sizeLegend(sized, theme)
    }
    let scale = null
    let groups = []
    let groupOf = rows.map(() => null)
    let tints
    const colour = encodings.colour
    if (colour && this.kinds.get(colour) === 'number') {
      scale = colourScale(numbers(fig.data.get(colour), rows), panel, theme, panel.options.palette)
      tints = scale.values.map((v) => scale.colour(v) ?? theme.muted)
    } else if (colour) {
      const column = fig.data.get(colour)
      groupOf = rows.map((i) => (missing(column.values[i]) ? null : label(column.values[i])))
      groups = ordered(column, rows).map(label)
      tints = groupOf.map((g) => (g == null ? theme.muted : this.colours.of(g)))
    } else tints = rows.map(() => this.colours.single)
    const hollow = encodings.hollow
      ? flags(fig.data.get(encodings.hollow), rows)
      : rows.map(() => false)
    const labels = encodings.label
      ? rows.map((i) => {
          const v = fig.data.get(encodings.label).values[i]
          return missing(v) ? null : label(v)
        })
      : rows.map(() => null)
    let points = rows
      .map((_, k) => ({
        x: x[k],
        y: y[k],
        diameter: diameter[k],
        colour: tints[k],
        hollow: hollow[k],
        text: [labels[k], groupOf[k] && this.colours.name(groupOf[k])].filter(Boolean).join(' · ')
      }))
      .filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y))
    if (encodings.size) {
      points = points
        .map((p, k) => [p, k])
        .sort((a, b) => b[0].diameter - a[0].diameter || a[1] - b[1])
      points = points.map(([p]) => p)
    }
    const opacity = theme.marks.pointOpacity
    const texts = points.map((p) => escape(p.text))
    const said = texts.some(Boolean)
    this.trace(
      {
        type: 'scatter',
        x: points.map((p) => p.x),
        y: points.map((p) => p.y),
        mode: 'markers',
        marker: {
          size: points.map((p) => p.diameter),
          color: points.map((p) => (p.hollow ? 'transparent' : rgba(p.colour, opacity))),
          line: {
            color: points.map((p) => p.colour),
            width: points.map((p) => (p.hollow ? theme.marks.line : 0))
          }
        },
        text: said ? texts : undefined,
        hoverinfo: said ? 'x+y+text' : 'x+y',
        showlegend: false
      },
      cell
    )
    if (scale && scale.values.some(Number.isFinite)) {
      this.trace(
        {
          type: 'scatter',
          x: [null],
          y: [null],
          mode: 'markers',
          marker: { color: [scale.low], showscale: true, ...this.colourbar(scale, cell) },
          showlegend: false,
          hoverinfo: 'skip'
        },
        cell
      )
    }
    for (const group of groups) {
      this.keyGroup(group, { size: theme.marks.marker + 3, color: this.colours.of(group) }, cell)
    }
    const hollowLabel = panel.options.hollow_label
    if (hollowLabel && hollow.some(Boolean)) {
      this.key(
        'hollow',
        hollowLabel,
        {
          size: theme.marks.marker + 3,
          color: 'transparent',
          line: { color: theme.muted, width: theme.marks.line }
        },
        cell
      )
    }
    const index = fig.panels.indexOf(panel)
    for (const [value, size] of legend) {
      const title = panel.axes.size.label
      this.trace(
        {
          type: 'scatter',
          x: [null],
          y: [null],
          mode: 'markers',
          marker: { size, color: rgba(theme.muted, opacity) },
          name: escape(powerText(value)),
          legendgroup: `size:${index}`,
          legendgrouptitle: title ? { text: escape(title) } : undefined,
          showlegend: true,
          hoverinfo: 'skip'
        },
        cell
      )
    }
    this.labels(panel, cell)
  }

  /** A scatter's legend entry for a colour group, shared with the lines of that group. */
  keyGroup(group, marker, cell) {
    const key = `group:${group}`
    if (this.shown.has(key)) return
    this.trace(
      {
        type: 'scatter',
        x: [null],
        y: [null],
        mode: 'markers',
        marker,
        hoverinfo: 'skip',
        ...this.legend(key, this.colours.name(group), `group:${this.colours.name(group)}`)
      },
      cell
    )
  }

  /**
   * The labels `labelPlaces` draws: those on their first line as one text
   * trace, a moved one as an annotation shifted to its line, each with its
   * mark's hover text; a panel where one moved takes the y range that holds
   * it (plotly.py's `_labels`).
   */
  labels(panel, cell) {
    const { labels, yRange } = this.labelPlaces(panel)
    if (!labels.length) return
    const first = labels.filter((p) => p.line === 0)
    if (first.length) {
      const said = first.some((p) => p.hover != null)
      this.trace(
        {
          type: 'scatter',
          x: values(first.map((p) => p.x)),
          y: values(first.map((p) => p.y)),
          mode: 'text',
          text: first.map((p) => escape(p.text)),
          textposition: 'top center',
          textfont: { size: TYPE.small, color: this.theme.text },
          showlegend: false,
          hovertext: said ? first.map((p) => escape(p.hover ?? '')) : undefined,
          hoverinfo: said ? 'text' : 'skip'
        },
        cell
      )
    }
    for (const point of labels.filter((p) => p.line > 0)) {
      const [shift, edge] = labelShift(point.line, point.down)
      // An annotation on a log axis is placed by the logarithm
      const x = panel.axes.x.scale === 'log' ? Math.log10(point.x) : point.x
      const y = panel.axes.y.scale === 'log' ? Math.log10(point.y) : point.y
      this.annotations.push({
        text: escape(point.text),
        xref: cell.xref,
        yref: cell.yref,
        x,
        y,
        xanchor: 'center',
        yanchor: edge,
        yshift: shift,
        showarrow: false,
        font: { size: TYPE.small, color: this.theme.text },
        hovertext: point.hover != null ? escape(point.hover) : undefined
      })
    }
    if (yRange) this.yaxis(cell).range = [...yRange]
  }

  /**
   * The line each of `labelled`'s labels is drawn on, or that it is dropped
   * (common.label_places). Labels are placed largest mark first; a label
   * whose estimated box would print over one already placed moves a line
   * further from its mark, up to LABEL_MOVES lines, and is dropped past that:
   * the weaker mark gives way. `yRange` is the y range that leaves room for
   * the moved labels, in the axis' units (log10 on a log axis), or null when
   * none moved or the spec sets the range.
   */
  labelPlaces(panel) {
    const found = labelled(this.fig, panel).map((p) => ({
      ...p,
      down: panel.primitive === 'sticks' && p.y < 0,
      line: 0
    }))
    if (found.length < 2) return { labels: found, yRange: null }
    const logX = panel.axes.x.scale === 'log'
    const logY = panel.axes.y.scale === 'log'
    const xs = found.map((p) => (logX ? Math.log10(p.x) : p.x))
    const tips = found.map((p) => (logY ? Math.log10(p.y) : p.y))
    const [low, scale] = this.xPixels(panel, [])
    const height = LAYOUT.panel * PLOT_HEIGHT_SHARE
    const spec = panel.axes.y.range
    let yLow
    let yHigh
    let room = null
    if (spec) {
      ;[yLow, yHigh] = spec.map((end) => (logY ? Math.log10(Number(end)) : Number(end)))
    } else {
      room = this.labelRoom(panel, tips, found, height)
      ;[yLow, yHigh] = room
    }
    const yScale = yHigh > yLow ? height / (yHigh - yLow) : 0
    const placed = []
    found.forEach((p, k) => {
      const centre = (xs[k] - low) * scale
      const half = textWidth(p.text, TYPE.small) / 2
      p.line = DROPPED
      for (let move = 0; move <= LABEL_MOVES; move++) {
        const box = labelBox(centre, half, (tips[k] - yLow) * yScale, move, p.down)
        if (!placed.some((other) => overlap(box, other))) {
          placed.push(box)
          p.line = move
          break
        }
      }
    })
    const moved = found.some((p) => p.line > 0)
    return { labels: found, yRange: moved ? room : null }
  }

  /**
   * The y range, in the axis' units, that holds a panel's marks as the
   * renderers widen them (a twentieth each side) and leaves room beyond each
   * labelled mark for its label's first line and LABEL_MOVES more: above the
   * mark, and below it too for one that moves down (common._label_room).
   */
  labelRoom(panel, tips, found, height) {
    const logY = panel.axes.y.scale === 'log'
    let marks = onScale(
      numbers(this.fig.data.get(panel.encodings.y), rowsOf(this.fig, panel)),
      panel.axes.y.scale
    )
    if (logY) marks = marks.map(Math.log10)
    marks = marks.filter(Number.isFinite)
    const ends = marks.length ? extent(marks) : []
    if (panel.primitive === 'sticks') ends.push(0) // a stick stands on zero
    ends.push(...tips)
    let [low, high] = extent(ends)
    const pad = high > low ? (high - low) / 20 : 0.5
    low -= pad
    high += pad
    const line = TYPE.small * LINE_HEIGHT
    const upShare = (LABEL_OFFSET + (LABEL_MOVES + 1) * line) / height
    const downShare = (LABEL_OFFSET + LABEL_MOVES * line) / height
    const ups = tips.filter((_, k) => !found[k].down)
    const downs = tips.filter((_, k) => found[k].down)
    if (upShare + (downs.length ? downShare : 0) >= 0.9) return [low, high]
    let span = high - low
    let top = high
    let bottom = low
    for (let i = 0; i < 200; i++) {
      top = Math.max(high, ...ups.map((t) => t + upShare * span))
      bottom = Math.min(low, ...downs.map((t) => t - downShare * span))
      if (top - bottom <= span * (1 + 1e-12)) break
      span = top - bottom
    }
    return [bottom, top]
  }

  sticks(panel, cell) {
    const { theme, fig } = this
    const { encodings } = panel
    const rows = rowsOf(fig, panel)
    const x = numbers(fig.data.get(encodings.x), rows)
    const y = numbers(fig.data.get(encodings.y), rows)
    let groupOf = rows.map(() => null)
    let tints
    if (panel.options.by_sign) {
      const high = token(theme, 'diverging.high')
      const low = token(theme, 'diverging.low')
      tints = y.map((v) => (v >= 0 ? high : low))
    } else if (encodings.group) {
      const column = fig.data.get(encodings.group)
      groupOf = rows.map((i) => (missing(column.values[i]) ? null : label(column.values[i])))
      tints = groupOf.map((g) => (g == null ? theme.muted : this.colours.of(g)))
    } else tints = rows.map(() => this.colours.single)
    const marked = encodings.mark
      ? flags(fig.data.get(encodings.mark), rows)
      : rows.map(() => false)
    const hover = hovers(fig, panel, rows)
    const sticks = rows
      .map((_, k) => ({
        x: x[k],
        y: y[k],
        colour: tints[k],
        group: groupOf[k],
        marked: marked[k],
        hover: hover[k]
      }))
      .filter((s) => Number.isFinite(s.x) && Number.isFinite(s.y))
    this.shapes.push({
      type: 'line',
      xref: `${cell.xref} domain`,
      yref: cell.yref,
      x0: 0,
      x1: 1,
      y0: 0,
      y1: 0,
      line: { color: theme.muted, width: theme.marks.rule },
      layer: 'below'
    })
    // One trace per group and colour: a line trace has one colour.
    const pairs = []
    for (const s of sticks) {
      if (!pairs.some(([g, c]) => g === s.group && c === s.colour)) pairs.push([s.group, s.colour])
    }
    for (const [group, colour] of pairs) {
      const mine = sticks.filter((s) => s.group === group && s.colour === colour)
      const lx = []
      const ly = []
      const lt = []
      for (const s of mine) {
        lx.push(s.x, s.x, null)
        ly.push(0, s.y, null)
        const text = s.hover != null ? escape(s.hover) : ''
        lt.push(text, text, null)
      }
      const said = mine.some((s) => s.hover != null)
      this.trace(
        {
          type: 'scatter',
          x: lx,
          y: ly,
          mode: 'lines',
          line: { color: colour, width: theme.marks.line },
          connectgaps: false,
          text: said ? lt : undefined,
          hoverinfo: said ? (group == null ? 'x+y+text' : 'x+y+text+name') : undefined,
          ...(group == null ? {} : { hoverlabel: { namelength: -1 } }),
          ...this.named(group)
        },
        cell
      )
    }
    const flagged = sticks.filter((s) => s.marked)
    if (flagged.length) {
      const text = panel.options.mark_label
      this.trace(
        {
          type: 'scatter',
          x: flagged.map((s) => s.x),
          y: flagged.map((s) => s.y),
          mode: 'markers',
          marker: {
            symbol: 'diamond',
            size: theme.marks.marker + 2,
            color: theme.warning,
            line: { color: theme.paper, width: 0.75 }
          },
          ...this.legend(`mark:${text}`, text, `mark:${text}`)
        },
        cell
      )
    }
    this.labels(panel, cell)
  }

  bars(panel, cell) {
    const { theme } = this
    const [place, found] = bars(this.fig, panel, theme)
    for (const group of place.groups) {
      const mine = found.filter((b) => b.group === group)
      if (!mine.length) continue
      const name = group != null ? escape(this.colours.name(group)) : ''
      this.trace(
        {
          type: 'bar',
          x: mine.map((b) => b.position),
          y: mine.map((b) => b.height),
          base: mine.map((b) => b.bottom),
          width: place.width,
          marker: { color: this.colours.of(group), line: { width: 0 } },
          customdata: mine.map((b) => escape(b.category)),
          hovertemplate: `%{customdata}: %{y}<extra>${name}</extra>`,
          ...this.named(group)
        },
        cell
      )
    }
    const spans = found.filter((b) => Number.isFinite(b.lo) && Number.isFinite(b.hi))
    if (spans.length) {
      this.trace(
        {
          type: 'scatter',
          x: spans.map((b) => b.position),
          y: spans.map((b) => (b.lo + b.hi) / 2),
          mode: 'markers',
          marker: { size: 0, color: 'transparent' },
          error_y: {
            type: 'data',
            symmetric: true,
            array: spans.map((b) => Math.abs(b.hi - b.lo) / 2),
            color: theme.text,
            thickness: 1,
            width: 3
          },
          hoverinfo: 'skip',
          showlegend: false
        },
        cell
      )
    }
    this.categories(place, cell)
  }

  box(panel, cell) {
    const { theme } = this
    const [place, found] = boxes(this.fig, panel, theme)
    for (const group of place.groups) {
      const mine = found.filter((b) => b.group === group)
      if (!mine.length) continue
      const colour = this.colours.of(group)
      let named = this.named(group)
      for (const hollow of [false, true]) {
        const part = mine.filter((b) => b.hollow === hollow)
        if (!part.length) continue
        const stats = {
          q1: part.map((b) => b.q1),
          median: part.map((b) => b.median),
          q3: part.map((b) => b.q3),
          lowerfence: part.map((b) => b.lo),
          upperfence: part.map((b) => b.hi)
        }
        if (panel.encodings.mean) {
          stats.mean = values(part.map((b) => b.mean))
          stats.boxmean = true
        }
        this.trace(
          {
            type: 'box',
            x: part.map((b) => b.position),
            width: place.width * 0.9,
            fillcolor: hollow ? 'transparent' : rgba(colour, theme.marks.boxOpacity),
            line: { color: colour, width: theme.marks.line },
            boxpoints: false,
            ...stats,
            ...named
          },
          cell
        )
        named = { ...named, showlegend: false }
      }
    }
    const hollowLabel = panel.options.hollow_label
    if (hollowLabel && found.some((b) => b.hollow)) {
      this.key(
        'hollow',
        hollowLabel,
        {
          symbol: 'square',
          size: 12,
          color: 'transparent',
          line: { color: theme.muted, width: theme.marks.line }
        },
        cell
      )
    }
    this.categories(place, cell)
  }

  categories(place, cell) {
    Object.assign(this.xaxis(cell), {
      tickmode: 'array',
      tickvals: place.categories.map((_, i) => i),
      ticktext: place.categories.map(escape),
      range: [-0.5, place.categories.length - 0.5],
      showgrid: false
    })
  }

  table(panel, cell) {
    const { theme } = this
    const table = tableOf(this.fig, panel)
    if (!table.headers.length) return
    const columns = table.headers.map((_, i) => table.rows.map((r) => escape(r[i])))
    const align = table.numeric.map((n) => (n ? 'right' : 'left'))
    const shade = blend(theme.warning, theme.paper, theme.marks.spanOpacity)
    const fills = table.marked.map((m) => (m ? shade : theme.paper))
    this.trace(
      {
        type: 'table',
        domain: { x: cell.x, y: cell.y },
        header: {
          values: table.headers.map((h) => `<b>${escape(h)}</b>`),
          fill: { color: theme.plot },
          line: { color: theme.axis },
          font: { size: TYPE.small, color: theme.text },
          align,
          height: LAYOUT.tableRow
        },
        cells: {
          values: columns,
          fill: { color: columns.map(() => fills) },
          line: { color: theme.axis },
          font: { size: TYPE.small, color: theme.text },
          align,
          height: LAYOUT.tableRow
        }
      },
      cell
    )
  }
}

/** A strip cell's width: the smallest step between two of its times, an hour for one. */
function stripWidth(column, rows) {
  const times = [...new Set(numbers(column, rows).filter(Number.isFinite))].sort((a, b) => a - b)
  const steps = times.slice(1).map((t, i) => t - times[i])
  return steps.length ? Math.min(...steps) : 3_600_000
}

/** A span's or a rule's time in milliseconds; a value that is not a time text, NaN. */
const msOf = (text) => (typeof text === 'string' ? parseTime(text).ms : NaN)

/** A span's or a rule's place on a time axis: its instant, as plotly places it. */
const instantOf = (text) => (typeof text === 'string' ? parseTime(text).instant : text)

/** A time's instant in nanoseconds, as the package places a mark's label. */
function parseInstant(text) {
  const match =
    /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})?$/.exec(
      text
    )
  if (!match) return Number(text)
  const [, y, mo, d, h, mi, s, fraction = '', offset] = match
  let ms = Date.UTC(+y, +mo - 1, +d, +h, +mi, +s)
  if (offset && offset !== 'Z') {
    const sign = offset[0] === '-' ? -1 : 1
    ms -= sign * (Number(offset.slice(1, 3)) * 60 + Number(offset.slice(4, 6))) * 60_000
  }
  return ms * 1e6 + Number(`0.${fraction || '0'}`) * 1e9
}

// --- facets ------------------------------------------------------------------------

/** How a host shows a compound's facets (time_scopes.md, 4.2). */
export const FACET_MODES = Object.freeze(['overlay', 'split', 'one'])

/**
 * The facet of each series a figure's summary names, by series key: its
 * adduct (the mechanism it is read under, `summary.species[].mechanism`)
 * and the neutral compound it is of (`formula`). A facet is a compound's:
 * only the series of a compound the figure draws under two adducts or more
 * have one. Any other series (a compound under one adduct, a reagent ion,
 * the TIC) has none, and every layout keeps it as it is.
 */
export function facetsOf(fig) {
  const species = (fig.summary?.species ?? []).filter((s) => s?.key && s.mechanism && s.formula)
  const adducts = new Map()
  for (const s of species) {
    if (!adducts.has(s.formula)) adducts.set(s.formula, new Set())
    adducts.get(s.formula).add(s.mechanism)
  }
  const out = new Map()
  for (const s of species) {
    if (adducts.get(s.formula).size > 1) {
      out.set(s.key, { facet: s.mechanism, compound: s.formula })
    }
  }
  return out
}

/** The facets a figure's series carry, in the order the summary lists them. */
export const facetValues = (fig) => [...new Set([...facetsOf(fig).values()].map((f) => f.facet))]

/**
 * A figure with its series panels laid out by facet, as the host's facet
 * control says:
 *
 * - `overlay`: the series of one compound in one panel, one trace per facet,
 *   each named with its facet in the legend;
 * - `split`: a panel per facet;
 * - `one`: only the series of one facet, `facet` (the first facet when it
 *   names none); a series without a facet stays.
 *
 * A figure whose series carry no facet is returned as it is. The spec's
 * frame is not touched: a panel keeps its rows by its `where`, which this
 * rewrites over the group column.
 */
export function faceted(fig, { mode = 'overlay', facet = null } = {}) {
  if (!FACET_MODES.includes(mode)) throw new Error(`no facet mode ${mode}`)
  const facets = facetsOf(fig)
  if (!facets.size) return fig
  const groupsOf = (panel) => {
    const column = fig.data.get(panel.encodings.group)
    return ordered(column, rowsOf(fig, panel)).map(label)
  }
  const isFaceted = (panel) =>
    panel.primitive === 'series' && typeof panel.encodings.y === 'string' && panel.encodings.group
  const keep = (panel, keys, title) => ({
    ...panel,
    title,
    where: { ...panel.where, [panel.encodings.group]: keys }
  })
  let panels
  if (mode === 'one') {
    const chosen = facet ?? facetValues(fig)[0]
    panels = fig.panels.flatMap((panel) => {
      if (!isFaceted(panel)) return [panel]
      const groups = groupsOf(panel)
      const kept = groups.filter((g) => !facets.has(g) || facets.get(g).facet === chosen)
      if (!kept.length) return []
      return [kept.length === groups.length ? panel : keep(panel, kept, panel.title)]
    })
  } else if (mode === 'split') {
    panels = fig.panels.flatMap((panel) => {
      if (!isFaceted(panel)) return [panel]
      const groups = groupsOf(panel)
      const parts = new Map()
      for (const g of groups) {
        const part = facets.get(g)?.facet ?? ''
        if (!parts.has(part)) parts.set(part, [])
        parts.get(part).push(g)
      }
      if (parts.size < 2) return [panel]
      return [...parts].map(([part, keys]) =>
        keep(panel, keys, [panel.title, part].filter(Boolean).join(' · '))
      )
    })
  } else {
    // A panel holding one compound's series only merges with the others of it.
    const compoundOf = (panel) => {
      const found = new Set(groupsOf(panel).map((g) => facets.get(g)?.compound))
      return found.size === 1 && !found.has(undefined) ? [...found][0] : null
    }
    const merged = new Map()
    panels = []
    for (const panel of fig.panels) {
      const compound = isFaceted(panel) ? compoundOf(panel) : null
      if (compound === null) {
        panels.push(panel)
        continue
      }
      if (!merged.has(compound)) {
        const entry = { at: panels.length, panel, keys: groupsOf(panel), others: [] }
        merged.set(compound, entry)
        panels.push(panel)
      } else {
        const entry = merged.get(compound)
        entry.keys.push(...groupsOf(panel).filter((g) => !entry.keys.includes(g)))
        entry.others.push(panel)
      }
    }
    for (const [compound, entry] of merged) {
      if (!entry.others.length) continue
      // The merged panel marks what any of its panels marked: the package puts
      // a run rule only on a panel whose series the run moves, and overlaid,
      // on the one panel when any of them is (series.py's panel()).
      const all = [entry.panel, ...entry.others]
      const union = (name, id) => {
        const seen = new Map()
        for (const p of all) for (const m of p.options[name] ?? []) seen.set(id(m), m)
        return [...seen.values()]
      }
      const panel = {
        ...entry.panel,
        options: {
          ...entry.panel.options,
          spans: union('spans', (s) => JSON.stringify([s.start, s.end, s.kind, s.label])),
          rules: union('rules', (r) => JSON.stringify([r.at, r.label]))
        }
      }
      panels[entry.at] = keep(panel, entry.keys, compound)
    }
  }
  if (!panels.length) return { ...fig, panels: fig.panels }
  return { ...fig, panels, names: facetNames(fig, panels, facets) }
}

/**
 * The names a faceted figure gives its series: a series that shares its
 * panel with another facet of its compound carries its facet in its name,
 * unless its name already does.
 */
function facetNames(fig, panels, facets) {
  const names = {}
  const shown = displayNames(fig)
  for (const panel of panels) {
    if (panel.primitive !== 'series' || !panel.encodings.group) continue
    const column = fig.data.get(panel.encodings.group)
    const groups = ordered(column, rowsOf(fig, panel)).map(label)
    for (const g of groups) {
      const mine = facets.get(g)
      if (!mine) continue
      const others = groups.filter(
        (o) =>
          o !== g && facets.get(o)?.compound === mine.compound && facets.get(o).facet !== mine.facet
      )
      const name = shown[g] ?? g
      if (others.length && !name.includes(mine.facet)) names[g] = `${name} ${mine.facet}`
    }
  }
  return names
}

/** The axis names of a figure drawn, x then y, as plotly.js names them. */
export const axisNames = (layout) =>
  Object.keys(layout)
    .filter((k) => /^[xy]axis\d*$/.test(k))
    .sort((a, b) => a[0].localeCompare(b[0]) || Number(a.slice(5) || 1) - Number(b.slice(5) || 1))

export { readFigure } from './figureFrame.js'
