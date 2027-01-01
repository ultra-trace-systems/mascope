// Reading a Figure spec's document: its frame, its times and its number
// formats, as the visual digests' package writes them
// (libraries/viz/src/mascope_viz/charts/spec.py, `Figure.to_json`).
//
// Pure: no Vue, no plotly. `figureSpec.js` draws from what this reads.

import { instantText, instantsOf, offsetAt, zoneName } from './timeTicks.js'

/** The version of the document this app reads; a later one is refused. */
export const FIGURE_SPEC_VERSION = 1

// --- times -------------------------------------------------------------------

// A time as the document writes it: ISO 8601, to the second or below, with
// its offset when its column has a zone.
const ISO = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})?$/

/**
 * A time of the document: its text, its wall-clock time (the text without
 * its offset, as a table cell writes it), its instant in milliseconds, and
 * that instant as plotly.js places it (`instant`: its UTC time without an
 * offset, since plotly.js knows no zones). A time without an offset is read
 * as UTC, which orders and spaces the times of a column without a zone as
 * their walls do.
 */
export function parseTime(text) {
  const match = ISO.exec(text)
  if (!match) throw new Error(`${JSON.stringify(text)} is not an ISO 8601 time`)
  const [, year, month, day, hour, minute, second, fraction = '', offset] = match
  const wall = text.slice(0, text.length - (offset?.length ?? 0))
  let ms = Date.UTC(+year, +month - 1, +day, +hour, +minute, +second)
  ms += Number(`0.${fraction || '0'}`) * 1000
  if (offset && offset !== 'Z') {
    const sign = offset[0] === '-' ? -1 : 1
    ms -= sign * (Number(offset.slice(1, 3)) * 60 + Number(offset.slice(4, 6))) * 60_000
  }
  return { iso: text, wall, ms, instant: instantText(ms) }
}

const offsetText = (offset) => {
  const minutes = Math.round(offset / 60_000)
  const sign = minutes < 0 ? '-' : '+'
  const abs = Math.abs(minutes)
  return `UTC${sign}${String(Math.floor(abs / 60)).padStart(2, '0')}:${String(abs % 60).padStart(2, '0')}`
}

/**
 * Times as a hover gives them (common.time_texts): the wall-clock time in
 * the column's zone (`2026-10-25 03:00`, its seconds when it has any), and
 * inside an hour the clocks repeat its UTC offset too
 * (`2026-10-25 03:00 (UTC+02:00)`), so the two readings of the hour can be
 * told apart. A gap null.
 */
export function hoverTimes(times, tz) {
  const zone = zoneName(tz)
  return times.map((time) => {
    if (time == null) return null
    const ms = typeof time === 'number' ? time : time.ms
    const offset = offsetAt(zone, ms)
    const wall = ms + offset
    const iso = new Date(Math.floor(wall / 1000) * 1000).toISOString()
    const text = iso.slice(0, 10) + ' ' + iso.slice(11, iso.slice(17, 19) === '00' ? 16 : 19)
    return instantsOf(zone, wall).length > 1 ? `${text} (${offsetText(offset)})` : text
  })
}

/** A time as a table cell or a note shows it: `2026-07-01 06:00`, seconds when asked. */
export function timeText(time, seconds) {
  const text = time.wall.replace('T', ' ')
  return seconds ? text.slice(0, 19) : text.slice(0, 16)
}

/** Whether a time has seconds or a fraction of one. */
export const hasSeconds = (time) => !/:00(\.0+)?$/.test(time.wall)

// --- the frame ---------------------------------------------------------------

/** What a column is, as the encodings take it, by its type in the document. */
const KIND = {
  time: 'time',
  number: 'number',
  integer: 'number',
  boolean: 'boolean',
  text: 'text',
  category: 'text'
}

/**
 * A column of the document read: its `kind` (time, number, boolean, text),
 * its zone, its categories in order (null for none), whether it holds
 * integers, and its values: a time parsed (`parseTime`), a number (NaN for a
 * gap), a boolean, a text, or null where it has none.
 */
function readColumn(column) {
  const kind = KIND[column.type]
  if (!kind) throw new Error(`column ${column.name} is of type ${column.type}`)
  let values
  if (kind === 'time') values = column.values.map((v) => (v == null ? null : parseTime(v)))
  else if (kind === 'number') values = column.values.map((v) => (v == null ? NaN : Number(v)))
  else values = column.values.map((v) => (v == null ? null : v))
  return {
    name: column.name,
    kind,
    tz: column.tz ?? null,
    categories: column.type === 'category' ? column.categories : null,
    integer: column.type === 'integer',
    values
  }
}

/**
 * A Figure spec's document read: its fields, its panels, and its frame as
 * columns by name. Refuses a document of a later version, whose vocabulary
 * this app may not know.
 */
export function readFigure(document) {
  if (!document || typeof document !== 'object') throw new Error('a figure is a JSON object')
  const version = document.figure_spec_version
  if (!Number.isInteger(version)) throw new Error('the document is not a Figure spec')
  if (version > FIGURE_SPEC_VERSION) {
    throw new Error(
      `the document is Figure spec version ${version}; this app reads version ${FIGURE_SPEC_VERSION}`
    )
  }
  const data = document.data ?? { columns: [] }
  const columns = new Map(data.columns.map((c) => [c.name, readColumn(c)]))
  return {
    id: document.id,
    title: document.title ?? '',
    subtitle: document.subtitle ?? '',
    columns: document.columns ?? 1,
    shareX: Boolean(document.share_x),
    panels: (document.panels ?? []).map(readPanel),
    context: document.context ?? {},
    summary: document.summary ?? {},
    notes: document.notes ?? [],
    length: data.length ?? data.columns[0]?.values.length ?? 0,
    data: columns
  }
}

/** The options each primitive takes, at their defaults (spec.py's PRIMITIVES). */
const MARKS = { spans: [], rules: [] }
export const OPTION_DEFAULTS = {
  series: { mode: 'marks', markers: false, colours: {}, names: {}, ...MARKS },
  strip: { width: null, mark_label: 'marked', ...MARKS },
  heatmap: {
    mode: 'marks',
    palette: 'sequential',
    centre: null,
    gap_label: 'no samples',
    rules: []
  },
  scatter: { top_n: 0, palette: 'sequential', colours: {}, hollow_label: '' },
  sticks: { top_n: 0, colours: {}, by_sign: false, mark_label: 'marked' },
  bars: { stack: false, colours: {} },
  box: { colours: {}, hollow_label: '' },
  table: { headers: {}, formats: {}, max_rows: 0, mark_label: 'marked' }
}

const AXIS = { label: '', scale: 'linear', range: null }

function readPanel(panel) {
  const defaults = OPTION_DEFAULTS[panel.primitive]
  if (!defaults) throw new Error(`no primitive ${panel.primitive}`)
  const axes = panel.axes ?? {}
  return {
    primitive: panel.primitive,
    title: panel.title ?? '',
    axes: Object.fromEntries(
      ['x', 'y', 'colour', 'size'].map((name) => [name, { ...AXIS, ...(axes[name] ?? {}) }])
    ),
    encodings: { ...panel.encodings },
    options: { ...defaults, ...(panel.options ?? {}) },
    where: panel.where ?? {}
  }
}

/** Each column's kind, by name. */
export const kinds = (fig) => new Map([...fig.data].map(([name, c]) => [name, c.kind]))

/**
 * The rows of the frame a panel draws, as indices: those its `where` keeps
 * (a column's value equal to one of a list).
 */
export function rowsOf(fig, panel) {
  const tests = Object.entries(panel.where).map(([name, values]) => {
    const column = fig.data.get(name)
    const wanted = new Set(values)
    return (i) => column && wanted.has(column.values[i])
  })
  const rows = []
  for (let i = 0; i < fig.length; i++) if (tests.every((test) => test(i))) rows.push(i)
  return rows
}

/** A value of a column is missing: null, or NaN for a number. */
export const missing = (value) =>
  value === null || value === undefined || (typeof value === 'number' && Number.isNaN(value))

/** A group's or a category's value as the text that names it (common.label). */
export function label(value) {
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'number' && Number.isInteger(value)) return String(value)
  if (value && typeof value === 'object' && 'wall' in value) return value.iso
  return String(value)
}

/**
 * A column's distinct values over `rows` in the order a renderer draws them:
 * a categorical's categories in their order, those it holds; any other's in
 * the order they first appear. Missing values left out (common.ordered).
 */
export function ordered(column, rows) {
  const held = []
  const seen = new Set()
  for (const i of rows) {
    const value = column.values[i]
    if (missing(value)) continue
    const key = column.kind === 'time' ? value.ms : value
    if (seen.has(key)) continue
    seen.add(key)
    held.push(value)
  }
  if (column.categories) return column.categories.filter((c) => seen.has(c))
  return held
}

/** A number column's values over `rows`, NaN for a gap; a time's in milliseconds. */
export function numbers(column, rows) {
  return rows.map((i) => {
    const value = column.values[i]
    if (missing(value)) return NaN
    if (column.kind === 'time') return value.ms
    return typeof value === 'number' ? value : Number(value)
  })
}

/** Values as an axis of `scale` draws them: on a log axis a value that is not positive is a gap. */
export const onScale = (values, scale) =>
  scale === 'log' ? values.map((v) => (v > 0 ? v : NaN)) : values

/** A boolean column over `rows` as flags, a missing value false. */
export const flags = (column, rows) => rows.map((i) => column.values[i] === true)

// --- durations ---------------------------------------------------------------

const UNITS = { D: 86_400_000, h: 3_600_000, min: 60_000, s: 1000, ms: 1, us: 0.001, ns: 1e-6 }

/** A duration as the spec writes it (`1h`, `90min`, `1D`) in milliseconds. */
export function duration(text) {
  const match = /^(\d+)(D|h|min|s|ms|us|ns)$/.exec(text)
  if (!match) throw new Error(`${JSON.stringify(text)} is not a fixed duration`)
  return Number(match[1]) * UNITS[match[2]]
}

// --- numbers as Python formats them -----------------------------------------

/** A number rounded to a whole one, a half to the even one, as Python's round. */
function roundHalfEven(value) {
  const floor = Math.floor(value)
  const rest = value - floor
  if (rest !== 0.5) return Math.round(value)
  return floor % 2 === 0 ? floor : floor + 1
}

const group = (digits) => digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',')

/** An exponent as Python writes it: a sign and at least two digits. */
const exponent = (e) => `e${e < 0 ? '-' : '+'}${String(Math.abs(e)).padStart(2, '0')}`

function scientific(value, decimals, strip) {
  let [mantissa, e] = value.toExponential(decimals).split('e')
  if (strip && mantissa.includes('.')) mantissa = mantissa.replace(/\.?0+$/, '')
  return mantissa + exponent(Number(e))
}

/** Python's `g` at `precision` significant digits; `alt` keeps one decimal (no type). */
function general(value, precision, alt = false) {
  if (value === 0) return Object.is(value, -0) ? '-0' : alt ? '0.0' : '0'
  const p = Math.max(precision, 1)
  const e = Number(value.toExponential(p - 1).split('e')[1])
  if (e >= -4 && e < p) {
    let text = value.toFixed(Math.max(p - 1 - e, 0))
    if (text.includes('.')) text = text.replace(/\.?0+$/, '')
    if (alt && !text.includes('.')) text += '.0'
    return text
  }
  return scientific(value, p - 1, true)
}

/**
 * A number in a table cell's format: the subset of Python's format
 * specification the spec takes (`[,][.N](e|f|g|%)`, `[,]d`, a precision
 * without a type), written as Python writes it.
 */
export function formatNumber(value, spec) {
  const match = /^(,?)(?:\.(\d{1,2}))?([efg%d]?)$/.exec(spec)
  if (!match) throw new Error(`${JSON.stringify(spec)} is not a number format`)
  const [, comma, digits, type] = match
  const precision = digits === undefined ? null : Number(digits)
  let text
  if (type === 'd') text = String(roundHalfEven(value))
  else if (type === 'f') text = value.toFixed(precision ?? 6)
  else if (type === '%') text = `${(value * 100).toFixed(precision ?? 6)}%`
  else if (type === 'e') text = scientific(value, precision ?? 6, false)
  else if (type === 'g') text = general(value, precision ?? 6)
  else text = general(value, precision ?? 17, true)
  if (!comma) return text
  const [, sign, whole, rest] = /^(-?)(\d+)(.*)$/.exec(text) ?? [null, '', text, '']
  return sign + group(whole) + rest
}

/** A number as a legend or a colour bar writes a round value: `50000`, `2e7`, `0.001`. */
export function powerText(value) {
  if (value >= 1e-3 && value < 1e6) return general(value, 6)
  const e = Math.floor(Math.log10(value) + 1e-9)
  return `${general(value / 10 ** e, 6)}e${e}`
}

/** A number as a hover shows it: four significant digits; null for a gap. */
export const valueText = (value) => (Number.isFinite(value) ? general(value, 4) : null)

// --- text ----------------------------------------------------------------------

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;' }

/** A text as plotly.js draws it literally: it reads a subset of HTML in its labels. */
export const escape = (text) => String(text).replace(/[&<>]/g, (c) => ESCAPES[c])

/**
 * A text in lines of at most `width` characters, broken at spaces, a word
 * longer than a line broken inside (Python's textwrap.wrap).
 */
export function wrap(text, width) {
  const lines = []
  let line = ''
  for (let word of text.split(/\s+/).filter(Boolean)) {
    while (word.length > width) {
      if (line) {
        lines.push(line)
        line = ''
      }
      lines.push(word.slice(0, width))
      word = word.slice(width)
    }
    if (!word) continue
    if (!line) line = word
    else if (line.length + 1 + word.length <= width) line += ` ${word}`
    else {
      lines.push(line)
      line = word
    }
  }
  if (line) lines.push(line)
  return lines.length ? lines : ['']
}
