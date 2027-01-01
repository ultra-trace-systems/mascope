/**
 * The window scope: a span of acquisition time inside the open batch
 * (docs/dev/time_scopes.md, sections 4.1 and 4.5). Free of Vue and the stores,
 * so the location schema, the scope store, the strip and the charts share one
 * reading of it.
 *
 * A window is `{t0, t1}`, two instants as ISO strings in UTC, t0 before t1. A
 * sample is in it when the sample's start falls inside it, both ends included.
 * A sample starts at its file's start plus its own `t0`, in seconds: the one
 * rule the finder, the scopes and the charts share (decision 17 of
 * docs/dev/sample_filters_and_metadata.md).
 */

const SECOND = 1000

/** Milliseconds of an ISO string or a Date, or null when it is no instant. */
const instant = (value) => {
  if (value == null || value === '') return null
  const ms = value instanceof Date ? value.getTime() : Date.parse(value)
  return Number.isFinite(ms) ? ms : null
}

// A naive local time (the file's `datetime`, as the instrument's clock wrote
// it) read as if it were UTC: what its wall clock says, in milliseconds.
const wallClock = (value) => {
  if (typeof value !== 'string' || !value) return null
  return instant(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`)
}

const seconds = (value) => (Number.isFinite(value) ? value : null)

/**
 * When the sample's file started, in milliseconds: its `datetime_utc`, or its
 * naive `datetime` read as UTC where the record carries no instant.
 */
export const fileStart = (sample) => instant(sample?.datetime_utc) ?? wallClock(sample?.datetime)

/** When the sample starts: its file's start plus its own `t0`. */
export const sampleStart = (sample) => {
  const start = fileStart(sample)
  return start == null ? null : start + (seconds(sample.t0) ?? 0) * SECOND
}

/**
 * When the sample ends: its file's start plus its own `t1`, else the file's
 * length; never before it starts.
 */
export const sampleEnd = (sample) => {
  const start = sampleStart(sample)
  if (start == null) return null
  const file = fileStart(sample)
  const t1 = seconds(sample.t1) ?? seconds(sample.length)
  const end = t1 == null ? start : file + t1 * SECOND
  return Math.max(start, end)
}

/** The middle of the sample: where the coverage strip marks it. */
export const sampleMid = (sample) => {
  const start = sampleStart(sample)
  return start == null ? null : (start + sampleEnd(sample)) / 2
}

/**
 * The acquisition clock's offset from UTC, in milliseconds: what the
 * instrument's clock read (`datetime`) less the instant (`datetime_utc`). Zero
 * where a record lacks either. The strip and the charts show acquisition time
 * in the instrument's own zone (decision 8 of time_scopes.md).
 */
export const acquisitionOffset = (sample) => {
  const local = wallClock(sample?.datetime)
  const utc = instant(sample?.datetime_utc)
  return local == null || utc == null ? 0 : local - utc
}

/** The offset of a batch: its first sample's that has one. */
export const batchOffset = (samples) => {
  for (const sample of samples ?? []) {
    if (sample?.datetime && sample?.datetime_utc) return acquisitionOffset(sample)
  }
  return 0
}

/** An ISO string in UTC, to the second. */
const iso = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z')

/**
 * A window from two instants in any order, to whole seconds and widened to
 * hold both ends (t0 down, t1 up); null when either is no instant or the two
 * are the same second.
 *
 * @param {number|string|Date} a
 * @param {number|string|Date} b
 * @returns {{t0: string, t1: string} | null}
 */
export const makeWindow = (a, b) => {
  const x = typeof a === 'number' ? a : instant(a)
  const y = typeof b === 'number' ? b : instant(b)
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null
  const t0 = Math.floor(Math.min(x, y) / SECOND) * SECOND
  const t1 = Math.ceil(Math.max(x, y) / SECOND) * SECOND
  return t1 > t0 ? { t0: iso(t0), t1: iso(t1) } : null
}

/**
 * Coerce anything (a stored value, a parsed link) into a window or null.
 *
 * @param {*} raw
 * @returns {{t0: string, t1: string} | null}
 */
export const normalizeWindow = (raw) => {
  if (!raw || typeof raw !== 'object') return null
  const t0 = instant(raw.t0)
  const t1 = instant(raw.t1)
  if (t0 == null || t1 == null || t1 <= t0) return null
  return makeWindow(t0, t1)
}

/** The window's ends in milliseconds, or null. */
export const windowSpan = (window) => {
  const n = normalizeWindow(window)
  return n ? { t0: instant(n.t0), t1: instant(n.t1) } : null
}

/** Whether two windows are the same span (both null included). */
export const windowsEqual = (a, b) => {
  const x = normalizeWindow(a)
  const y = normalizeWindow(b)
  return x === y || (x != null && y != null && x.t0 === y.t0 && x.t1 === y.t1)
}

/** Whether the sample starts inside the window; with no window, every sample is. */
export const inWindow = (sample, window) => {
  const span = windowSpan(window)
  if (!span) return true
  const start = sampleStart(sample)
  return start != null && start >= span.t0 && start <= span.t1
}

/** The samples inside the window, in their order; all of them for none. */
export const samplesInWindow = (samples, window) => {
  const list = samples ?? []
  const span = windowSpan(window)
  if (!span) return list
  return list.filter((sample) => inWindow(sample, window))
}

/**
 * What the coverage strip draws: the batch's extent, from its first sample's
 * start to its last sample's end, and one mark per sample at its middle.
 *
 * @param {object[]} samples
 * @returns {{start: number, end: number, marks: {id: string, at: number, start: number, end: number}[]} | null}
 */
export const coverage = (samples) => {
  const marks = []
  for (const sample of samples ?? []) {
    const start = sampleStart(sample)
    if (start == null) continue
    const end = sampleEnd(sample)
    marks.push({ id: sample.sample_item_id, at: (start + end) / 2, start, end })
  }
  if (!marks.length) return null
  marks.sort((a, b) => a.at - b.at)
  let start = Infinity
  let end = -Infinity
  for (const mark of marks) {
    start = Math.min(start, mark.start)
    end = Math.max(end, mark.end)
  }
  // A batch of one instant still needs a width to draw on.
  if (end <= start) {
    start -= 30 * SECOND
    end += 30 * SECOND
  }
  return { start, end, marks }
}

/**
 * What the coverage strip draws for counts: from the first bar's start to the
 * last one's end, and what the two are called.
 *
 * @param {{id: string, start: number, end: number}[]} bars - in time order
 * @returns {{start: number, end: number, first: string, last: string} | null}
 */
export const barsExtent = (bars) =>
  bars?.length
    ? { start: bars[0].start, end: bars.at(-1).end, first: bars[0].id, last: bars.at(-1).id }
    : null

const pad = (n, width = 2) => String(n).padStart(width, '0')

/**
 * Milliseconds as the instrument's clock read them, `YYYY-MM-DD HH:MM:SS`:
 * the form Plotly reads a date axis' range in, and the strip shows.
 */
export const wallTime = (ms, offset = 0) => {
  const d = new Date(ms + offset)
  return (
    `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ` +
    `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`
  )
}

/** The zone an offset is, as the strip names it: `UTC`, `UTC+02:00`. */
export const zoneLabel = (offset = 0) => {
  if (!offset) return 'UTC'
  const minutes = Math.round(Math.abs(offset) / 60000)
  return `UTC${offset < 0 ? '-' : '+'}${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`
}

/** A duration in words short enough for the strip: `45 s`, `12 min`, `3 h 5 min`, `2 d 4 h`. */
export const durationLabel = (ms) => {
  const s = Math.round(Math.max(0, ms) / SECOND)
  if (s < 60) return `${s} s`
  const min = Math.round(s / 60)
  if (min < 60) return `${min} min`
  const h = Math.floor(min / 60)
  if (h < 24) return min % 60 ? `${h} h ${min % 60} min` : `${h} h`
  const d = Math.floor(h / 24)
  return h % 24 ? `${d} d ${h % 24} h` : `${d} d`
}

/**
 * The x range a batch time chart takes for the window, in the chart's own
 * units: on the Datetime axis the window's ends on the acquisition clock, as
 * the axis plots each sample's `datetime`; on Time of day the same clock on the
 * chart's dummy day, where the window lies within one day. Null for no window
 * and for any other axis, which has no time to range over.
 *
 * @param {{t0: string, t1: string} | null} window
 * @param {object[]} samples - the batch's samples, for the acquisition clock
 * @param {string | undefined} xField - the field the chart's x axis plots
 * @returns {string[] | null}
 */
export const windowAxisRange = (window, samples, xField) => {
  const span = windowSpan(window)
  if (!span) return null
  const offset = batchOffset(samples)
  const from = wallTime(span.t0, offset)
  const to = wallTime(span.t1, offset)
  if (xField === 'datetime') return [from, to]
  if (xField === 'time_of_day') {
    if (from.slice(0, 10) !== to.slice(0, 10)) return null
    return [`1970-01-01 ${from.slice(11)}`, `1970-01-01 ${to.slice(11)}`]
  }
  return null
}
