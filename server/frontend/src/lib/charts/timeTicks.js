// The tick rule of a time axis, as the visual digests' package ticks one
// (libraries/viz/src/mascope_viz/render/common.py, `time_ticks`; its page
// copy render/time_ticks.js, which this module follows line for line, and
// tests/fixtures/time_ticks.json, which pins both):
//
// 1. A time is placed at its instant: an hour is always as long.
// 2. The finest step of STEPS that makes at most max(3, length / 110) ticks
//    over the range.
// 3. A tick stands at every round time of that step on the zone's wall
//    clock that falls in the range, at each instant that wall-clock time
//    names: twice where clocks go back, never where they go forward.
// 4. Its label is its wall-clock time: a year, a month (its year in
//    January), a day (its month on the 1st), an hour and minute or a second
//    (the date at midnight).
//
// plotly.js keeps a list of ticks as it is, so `followTimeTicks` ticks a
// drawn figure's time axes again whenever their range or size changes.
//
// Pure but for `followTimeTicks`, which talks to a drawn plot.

/** CSS pixels of an axis' length for each tick on a time axis. */
export const TICK_SPACING = 110

/** Where a drawn figure's layout names its time axes and their zones (plotly.py's TIME_AXES). */
export const TIME_AXES = 'mascope_time_axes'

const SECOND = 1000
const DAY = 86_400_000

/** A unit's length in milliseconds, a month and a year on average. */
const UNIT_MS = {
  second: SECOND,
  minute: 60 * SECOND,
  hour: 3600 * SECOND,
  day: DAY,
  month: (DAY * 365.25) / 12,
  year: DAY * 365.25
}

/** The steps a time axis ticks at, finest first: a unit and a count of it. */
const STEPS = [
  ['second', [1, 2, 5, 10, 15, 30]],
  ['minute', [1, 2, 5, 10, 15, 30]],
  ['hour', [1, 2, 3, 4, 6, 12]],
  ['day', [1, 2, 7, 14]],
  ['month', [1, 2, 3, 6]],
  ['year', [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]]
].flatMap(([unit, counts]) => counts.map((count) => [unit, count]))

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

const FIXED = /^([+-])(\d\d):(\d\d)$/

const formats = new Map()

const pad = (n) => String(n).padStart(2, '0')

/**
 * A zone as the rule takes it: an IANA name, `UTC`, or a fixed offset
 * `+05:30`. A column without a zone is UTC.
 */
export const zoneName = (tz) => tz || 'UTC'

/** `zone`'s UTC offset at the instant `ms`, in milliseconds. */
export function offsetAt(zone, ms) {
  if (zone === 'UTC') return 0
  const fixed = FIXED.exec(zone)
  if (fixed)
    return (fixed[1] === '-' ? -1 : 1) * (Number(fixed[2]) * 60 + Number(fixed[3])) * 60_000
  let format = formats.get(zone)
  if (!format) {
    format = new Intl.DateTimeFormat('en-US', {
      timeZone: zone,
      hourCycle: 'h23',
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      second: 'numeric'
    })
    formats.set(zone, format)
  }
  const whole = Math.floor(ms / SECOND) * SECOND
  const parts = Object.fromEntries(
    format.formatToParts(new Date(whole)).map((p) => [p.type, p.value])
  )
  const wall = new Date(0)
  wall.setUTCFullYear(Number(parts.year), Number(parts.month) - 1, Number(parts.day))
  wall.setUTCHours(Number(parts.hour) % 24, Number(parts.minute), Number(parts.second), 0)
  return wall.getTime() - whole
}

/** A wall-clock time held as milliseconds, as if it were UTC. */
function fields(wall) {
  const t = new Date(wall)
  return {
    year: t.getUTCFullYear(),
    month: t.getUTCMonth() + 1,
    day: t.getUTCDate(),
    hour: t.getUTCHours(),
    minute: t.getUTCMinutes(),
    second: t.getUTCSeconds()
  }
}

function wallOf(year, month, day = 1) {
  const t = new Date(0)
  t.setUTCFullYear(year, month - 1, day)
  return t.getTime()
}

/**
 * The instants at which `zone`'s clock reads `wall` (a wall-clock time held
 * as milliseconds): two where clocks go back, none where they go forward.
 */
export function instantsOf(zone, wall) {
  const offsets = [...new Set([offsetAt(zone, wall - DAY), offsetAt(zone, wall + DAY)])]
  return offsets
    .filter((o) => offsetAt(zone, wall - o) === o)
    .map((o) => wall - o)
    .sort((a, b) => a - b)
}

/** The round wall-clock times of a step from `start` to `end`. */
function rounds(start, end, unit, count) {
  const walls = []
  if (unit === 'second' || unit === 'minute' || unit === 'hour') {
    const size = UNIT_MS[unit] * count
    for (let w = -Math.floor(-start / size) * size; w <= end; w += size) walls.push(w)
    return walls
  }
  const first = fields(start)
  const last = fields(end)
  if (unit === 'day') {
    for (let w = wallOf(first.year, first.month, first.day); w <= end; w += DAY) {
      const { day } = fields(w)
      if ((day - 1) % count === 0 && day + count <= 32) walls.push(w)
    }
  } else if (unit === 'month') {
    let { year, month } = first
    while (year < last.year || (year === last.year && month <= last.month)) {
      if ((month - 1) % count === 0) walls.push(wallOf(year, month))
      if (month === 12) {
        year += 1
        month = 1
      } else month += 1
    }
  } else {
    for (let y = first.year; y <= last.year; y += 1) {
      if (((y % count) + count) % count === 0) walls.push(wallOf(y, 1))
    }
  }
  return walls.filter((w) => w >= start && w <= end)
}

function tickLabel(wall, unit) {
  const t = fields(wall)
  if (unit === 'year') return String(t.year)
  if (unit === 'month') return t.month === 1 ? String(t.year) : MONTHS[t.month - 1]
  if (unit === 'day') return t.day === 1 ? MONTHS[t.month - 1] : pad(t.day)
  if (t.hour === 0 && t.minute === 0 && t.second === 0)
    return `${MONTHS[t.month - 1]}-${pad(t.day)}`
  const text = `${pad(t.hour)}:${pad(t.minute)}`
  return unit === 'second' ? `${text}:${pad(t.second)}` : text
}

/**
 * The instants from `low` to `high` of the round times of a step on
 * `zone`'s wall clock: each wall-clock time at each instant it names.
 */
function ticksBy(low, high, zone, unit, count) {
  const lows = low + offsetAt(zone, low)
  const highs = high + offsetAt(zone, high)
  // The wall clock runs back over a fold: widen its range by as much.
  const margin =
    high - low > DAY
      ? DAY
      : Math.abs(highs - lows - (high - low)) + Math.trunc(UNIT_MS[unit] * count)
  const found = new Set()
  for (const wall of rounds(
    Math.min(lows, highs) - margin,
    Math.max(lows, highs) + margin,
    unit,
    count
  )) {
    for (const t of instantsOf(zone, wall)) if (t >= low && t <= high) found.add(t)
  }
  return [...found].sort((a, b) => a - b)
}

/**
 * The ticks of a time axis from `low` to `high` (milliseconds since 1970
 * UTC), `length` CSS pixels long, in `zone`: `[{ at, label }]`, each its
 * instant and its wall-clock time in the zone.
 */
export function timeTicks(low, high, zone, length) {
  low = Math.trunc(low)
  high = Math.trunc(high)
  if (high < low) [low, high] = [high, low]
  const most = Math.max(3, Math.floor(length / TICK_SPACING))
  let found = []
  let unit = STEPS.at(-1)[0]
  for (const [stepUnit, count] of STEPS) {
    unit = stepUnit
    // A step whose ticks would number twice too many, by its length, is
    // passed over without counting them.
    if (high - low > UNIT_MS[unit] * count * (2 * most - 1)) continue
    found = ticksBy(low, high, zone, unit, count)
    if (found.length <= most) break
  }
  return found.map((t) => ({ at: t, label: tickLabel(t + offsetAt(zone, t), unit) }))
}

/**
 * An instant as plotly.js places it on a date axis, which knows no zones:
 * its UTC time, without an offset, to the second, or to the microsecond
 * when it has a fraction (the package's `common.instants`).
 */
export function instantText(ms) {
  const whole = Math.floor(ms / SECOND) * SECOND
  const text = new Date(whole).toISOString().slice(0, 19)
  const micro = Math.round((ms - whole) * 1000)
  return micro > 0 && micro < 1_000_000 ? `${text}.${String(micro).padStart(6, '0')}` : text
}

/** An end of a plotly.js date axis' range, which it gives as its UTC time, in milliseconds. */
export function parseRangeEnd(value) {
  if (typeof value === 'number') return value
  const m = /^(-?\d+)-(\d\d)-(\d\d)(?:[ T](\d\d)(?::(\d\d)(?::(\d\d)(\.\d+)?)?)?)?/.exec(
    String(value)
  )
  if (!m) return NaN
  const t = new Date(0)
  t.setUTCFullYear(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
  t.setUTCHours(
    Number(m[4] || 0),
    Number(m[5] || 0),
    Number(m[6] || 0),
    Math.round(Number(m[7] || 0) * 1000)
  )
  return t.getTime()
}

/**
 * The ticks of each time axis a drawn plot names in its layout's meta
 * (`TIME_AXES`), for the range and length plotly.js drew it at: a relayout
 * patch, or null when there is nothing to tick.
 */
export function tickPatch(plot) {
  const axes = plot?.layout?.meta?.[TIME_AXES]
  const full = plot?._fullLayout
  if (!axes || !full) return null
  const patch = {}
  let changed = false
  for (const [name, zone] of Object.entries(axes)) {
    const axis = full[name]
    if (!axis?.range || !axis._length) continue
    const low = parseRangeEnd(axis.range[0])
    const high = parseRangeEnd(axis.range[1])
    if (!Number.isFinite(low) || !Number.isFinite(high)) continue
    const found = timeTicks(low, high, zone, axis._length)
    patch[`${name}.tickmode`] = 'array'
    patch[`${name}.tickvals`] = found.map((t) => instantText(t.at))
    patch[`${name}.ticktext`] = found.map((t) => t.label)
    changed = true
  }
  return changed ? patch : null
}

const OURS = /\.(tickmode|tickvals|ticktext)$/

/**
 * Tick a drawn plot's time axes by the rule, and again whenever their range
 * or size changes (time_ticks.js's `follow`): plotly.js keeps a list of
 * ticks as it is, so a zoom would otherwise keep the ticks of the full
 * range. A plot whose layout names no time axis is left alone.
 */
export function followTimeTicks(plot, Plotly) {
  if (!plot?.layout?.meta?.[TIME_AXES]) return
  const update = () => {
    const patch = tickPatch(plot)
    if (patch) Plotly.relayout(plot, patch)
  }
  if (!plot.__mascopeTimeTicks) {
    plot.__mascopeTimeTicks = true
    plot.on('plotly_relayout', (event) => {
      const keys = Object.keys(event ?? {})
      // Its own patch says nothing new
      if (!(keys.length > 0 && keys.every((key) => OURS.test(key)))) update()
    })
  }
  update()
}
