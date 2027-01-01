/**
 * The sample filter, grammar version 1 (docs/dev/sample_filters_and_metadata.md,
 * section 4.1): the one object the finder sends, its location carries and a
 * batch keeps as its recipe. Free of Vue and the stores, so the location
 * schema, the finder's store and the dialogs share one reading of it.
 *
 * `{v: 1}` selects the whole acquisition record. Every clause given must hold;
 * a list inside a clause is any-of. The forms and their folding are the
 * server's (`filter_schema.py`), which has the last word: what reads here is
 * what it would accept, so a filter kept here is never refused for its shape.
 */

export const FILTER_VERSION = 1

/** The clauses, in the order the server writes them. */
export const CLAUSES = [
  'datetime_utc',
  'instrument',
  'chemistry',
  'polarity',
  'mz_range',
  'instrument_type',
  'method',
  'ms2'
]

/** The clauses that are a list of values, any of which may hold. */
const LIST_CLAUSES = ['instrument', 'chemistry', 'polarity', 'instrument_type', 'method']

/** The step the m/z range facet rounds to, and a `rounded` clause lies on. */
const MZ_STEP = 10

const DAY = 24 * 60 * 60 * 1000

/** The filter that selects every acquisition sample the caller can read. */
export const emptyFilter = () => ({ v: FILTER_VERSION })

const isObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value)

// A time with no offset is UTC, as the server reads it, not this browser's.
const OFFSET = /([zZ]|[+-]\d\d:?\d\d)$/
const instant = (value) => {
  if (typeof value !== 'string' || !value) return null
  const text = value.includes('T') && !OFFSET.test(value) ? `${value}Z` : value
  const ms = Date.parse(text)
  return Number.isFinite(ms) ? ms : null
}

/** An instant as the filter writes it: ISO in UTC, no fraction where it has none. */
const iso = (ms) => new Date(ms).toISOString().replace('.000Z', 'Z')

const readDatetime = (raw) => {
  if (!isObject(raw)) return null
  const from = instant(raw.from)
  const to = instant(raw.to)
  if (from == null && to == null) return null
  if (from != null && to != null && to <= from) return null
  const range = {}
  if (from != null) range.from = iso(from)
  if (to != null) range.to = iso(to)
  return range
}

// What one value of each list clause may be, folded as the server keys it;
// undefined for one that is none.
const text = (value) => (typeof value === 'string' ? value : undefined)
const READ_VALUE = {
  instrument: (value) => text(value)?.trim().toLowerCase() || undefined,
  // A chemistry key may be empty: a mode with no mechanisms has that one.
  chemistry: (value) => (value === null ? null : text(value)),
  polarity: (value) => (['+', '-', null].includes(value) ? value : undefined),
  instrument_type: (value) => (['orbi', 'tof'].includes(value) ? value : undefined),
  method: (value) => text(value)?.trim().toLowerCase()
}

/** The values sorted, each once, a null last. */
const sortedOnce = (values) =>
  [...new Set(values)].sort((a, b) => {
    if (a === null || b === null) return Number(a === null) - Number(b === null)
    return a < b ? -1 : 1
  })

const readList = (clause) => (raw) => {
  if (!Array.isArray(raw)) return null
  const values = raw.map(READ_VALUE[clause]).filter((value) => value !== undefined)
  return values.length ? sortedOnce(values) : null
}

const pair = (raw, holds = () => true) =>
  Array.isArray(raw) &&
  raw.length === 2 &&
  raw.every((end) => Number.isFinite(end) && holds(end)) &&
  raw[1] >= raw[0]
    ? [raw[0], raw[1]]
    : null

const readMz = (raw) => {
  if (!isObject(raw)) return null
  if (raw.none === true) return { none: true }
  for (const form of ['covers', 'overlaps', 'rounded']) {
    const holds = (end) => end >= 0 && (form !== 'rounded' || end % MZ_STEP === 0)
    const ends = pair(raw[form], holds)
    if (ends) return { [form]: ends }
  }
  return null
}

const readMs2 = (raw) => {
  if (!isObject(raw)) return null
  if (typeof raw.has === 'boolean') return { has: raw.has }
  const given = raw.precursor
  if (!isObject(given) || !(given.mz > 0) || !(given.tolerance >= 0)) return null
  const precursor = { mz: given.mz, tolerance: given.tolerance }
  if (text(given.activation_kind)) precursor.activation_kind = given.activation_kind
  const nce = pair(given.nce)
  if (nce) precursor.nce = nce
  return { precursor }
}

const READ_CLAUSE = {
  datetime_utc: readDatetime,
  ...Object.fromEntries(LIST_CLAUSES.map((clause) => [clause, readList(clause)])),
  mz_range: readMz,
  ms2: readMs2
}

/**
 * Coerce anything (a stored value, a parsed link, a batch's recipe) into a
 * filter: each clause that reads, folded and in the server's order, and the
 * others left out. Two filters that select the same samples by their spelling
 * are one object, so they compare as text.
 *
 * @param {*} raw
 * @returns {{v: number}} the filter; `{v: 1}` when nothing of it reads
 */
export const normalizeFilter = (raw) => {
  const filter = emptyFilter()
  if (!isObject(raw) || raw.v !== FILTER_VERSION) return filter
  for (const clause of CLAUSES) {
    const value = READ_CLAUSE[clause](raw[clause])
    if (value != null) filter[clause] = value
  }
  return filter
}

/** Whether a filter selects everything: it has no clause. */
export const isEmptyFilter = (filter) =>
  !CLAUSES.some((clause) => normalizeFilter(filter)[clause] != null)

/** Whether two filters are the same, whatever order or spelling they are in. */
export const filtersEqual = (a, b) =>
  JSON.stringify(normalizeFilter(a)) === JSON.stringify(normalizeFilter(b))

/** A filter with one clause replaced, or dropped for null. */
export const withClause = (filter, clause, value) =>
  normalizeFilter({ ...filter, v: FILTER_VERSION, [clause]: value })

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)

// The clause that selects a facet's bucket, for the clauses that hold one
// form rather than a list (the server's `filter_schema`, "Facets").
const BUCKET_CLAUSE = {
  mz_range: (value) => (value === null ? { none: true } : { rounded: value }),
  ms2: (value) => ({ has: value })
}

/** Whether the filter selects a facet's bucket by name. */
export const hasValue = (filter, clause, value) => {
  const given = filter?.[clause]
  if (given == null) return false
  if (LIST_CLAUSES.includes(clause)) return given.includes(value)
  return same(given, BUCKET_CLAUSE[clause](value))
}

/**
 * The filter with a facet's bucket switched: added to a list clause, or taken
 * out of it; a clause that holds one form takes the bucket in place of what
 * it held.
 *
 * @param {object} filter
 * @param {string} clause
 * @param {*} value - the bucket's value, null included
 * @returns {object}
 */
export const toggleValue = (filter, clause, value) => {
  const on = hasValue(filter, clause, value)
  if (!LIST_CLAUSES.includes(clause)) {
    return withClause(filter, clause, on ? null : BUCKET_CLAUSE[clause](value))
  }
  const given = filter?.[clause] ?? []
  return withClause(filter, clause, on ? given.filter((v) => v !== value) : [...given, value])
}

/**
 * A facet's rows: the server's buckets in their order, each with whether the
 * filter selects it, then the selected values no bucket holds, with a count of
 * 0. The server leaves out a value no sample holds under the other clauses,
 * and one chosen has to stay in view to be taken out again.
 *
 * @param {object} filter
 * @param {string} clause
 * @param {{value: *, count: number, label?: string}[] | null | undefined} buckets
 * @returns {{value: *, count: number, label?: string, on: boolean}[]}
 */
export const mergeFacet = (filter, clause, buckets) => {
  const rows = (buckets ?? []).map((bucket) => ({
    ...bucket,
    on: hasValue(filter, clause, bucket.value)
  }))
  const held = selectedValues(filter, clause).filter(
    (value) => !rows.some((row) => same(row.value, value))
  )
  return [...rows, ...held.map((value) => ({ value, count: 0, on: true }))]
}

// The bucket values a clause names. An m/z range or an MS2 clause in a form no
// bucket has (`covers`, `precursor`) names none.
const selectedValues = (filter, clause) => {
  const given = filter?.[clause]
  if (given == null) return []
  if (LIST_CLAUSES.includes(clause)) return given
  if (clause === 'mz_range') return given.none ? [null] : given.rounded ? [given.rounded] : []
  return typeof given.has === 'boolean' ? [given.has] : []
}

/**
 * A time clause from two instants, in whole UTC days: from the start of the
 * first one's day to the end of the last one's. Either may be null, for an
 * open end.
 *
 * @param {number | null} a - milliseconds
 * @param {number | null} b - milliseconds
 * @returns {{from?: string, to?: string} | null}
 */
export const dayRange = (a, b) => {
  const from = a == null ? null : Math.floor(a / DAY) * DAY
  const to = b == null ? null : Math.ceil(b / DAY) * DAY
  return readDatetime({
    from: from == null ? null : iso(from),
    to: to == null ? null : iso(from != null && to <= from ? from + DAY : to)
  })
}

/** The time clause's ends in milliseconds, each null where it is open. */
export const rangeEnds = (filter) => ({
  from: instant(filter?.datetime_utc?.from),
  to: instant(filter?.datetime_utc?.to)
})

/**
 * The `datetime_utc` facet as the coverage strip draws it: one bar per UTC
 * month, over the month.
 *
 * @param {{value: string, count: number}[] | null | undefined} buckets
 * @returns {{id: string, start: number, end: number, count: number}[]}
 */
export const monthBars = (buckets) =>
  (buckets ?? []).map(({ value, count }) => {
    const [year, month] = value.split('-').map(Number)
    return { id: value, start: Date.UTC(year, month - 1), end: Date.UTC(year, month), count }
  })

/** A filter as the address bar writes it; null for one that selects everything. */
export const filterParam = (filter) => {
  const normal = normalizeFilter(filter)
  return isEmptyFilter(normal) ? null : JSON.stringify(normal)
}

/** The filter an address holds, or null where it holds none that reads. */
export const parseFilterParam = (value) => {
  if (!value) return null
  try {
    const filter = normalizeFilter(JSON.parse(value))
    return isEmptyFilter(filter) ? null : filter
  } catch {
    return null
  }
}
