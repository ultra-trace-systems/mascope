/**
 * The finder's words: what each clause and each of its values is called in the
 * facet column and on a chip. Free of Vue and the stores; the names of the
 * instruments and the chemistries, which only the data knows, are passed in.
 */
import { INSTRUMENT_TYPE_LABELS } from '@/lib/batchChart'
import { wallTime } from '@/lib/scope/window'

import { CLAUSES, normalizeFilter, rangeEnds, withClause, toggleValue } from './filter'

const DAY = 24 * 60 * 60 * 1000

/** Each clause's name, as the facet column heads it and a chip opens with. */
export const CLAUSE_LABELS = {
  datetime_utc: 'Acquired',
  instrument: 'Instrument',
  chemistry: 'Chemistry',
  polarity: 'Polarity',
  mz_range: 'm/z range',
  instrument_type: 'Instrument type',
  method: 'Method',
  ms2: 'MS2'
}

/** The facets listed in the column, in its order; the time has its own control. */
export const FACET_COLUMN = [
  'instrument',
  'chemistry',
  'polarity',
  'instrument_type',
  'mz_range',
  'method',
  'ms2'
]

const POLARITY_LABELS = { '+': 'Positive', '-': 'Negative' }

/** The key an instrument is filtered by: its name trimmed, in lower case. */
export const instrumentKey = (name) => (name ?? '').trim().toLowerCase()

/** A mode's chemistry key: its mechanism ids, each once, sorted and joined. */
export const chemistryKey = (mechanismIds) =>
  [...new Set((mechanismIds ?? []).filter(Boolean).map(String))].sort().join(',')

/**
 * The names the keys of a filter stand for: an instrument's spelling, and the
 * ionization modes of a chemistry. Read from the lists the app holds, and from
 * the facets' own labels over them, which name what the samples recorded.
 *
 * @param {object} [sources]
 * @param {{instrument: string}[]} [sources.instruments]
 * @param {{ionization_mode_name: string, ionization_mechanism_ids: string[]}[]} [sources.modes]
 * @param {object} [sources.facets] - the facets of the last answer
 * @returns {{instrument: Map<string, string>, chemistry: Map<string, string>}}
 */
export const filterNames = ({ instruments, modes, facets } = {}) => {
  const instrument = new Map(
    (instruments ?? []).map((i) => [instrumentKey(i.instrument), i.instrument])
  )
  const byChemistry = new Map()
  for (const mode of modes ?? []) {
    const key = chemistryKey(mode.ionization_mechanism_ids)
    byChemistry.set(key, (byChemistry.get(key) ?? new Set()).add(mode.ionization_mode_name))
  }
  const chemistry = new Map(
    [...byChemistry].map(([key, names]) => [key, [...names].sort().join(' / ')])
  )
  for (const { value, label } of facets?.instrument ?? []) if (label) instrument.set(value, label)
  for (const { value, label } of facets?.chemistry ?? []) if (label) chemistry.set(value, label)
  return { instrument, chemistry }
}

/**
 * What a value of a clause is called.
 *
 * @param {string} clause
 * @param {*} value - a facet bucket's value, null included
 * @param {ReturnType<typeof filterNames>} [names]
 * @returns {string}
 */
export const valueLabel = (clause, value, names) => {
  switch (clause) {
    case 'instrument':
      return names?.instrument.get(value) ?? value
    case 'chemistry':
      return value === null ? 'No chemistry' : (names?.chemistry.get(value) ?? 'Unknown chemistry')
    case 'polarity':
      return POLARITY_LABELS[value] ?? 'No polarity'
    case 'instrument_type':
      return INSTRUMENT_TYPE_LABELS[value] ?? 'Unknown type'
    case 'mz_range':
      return value === null ? 'No m/z range' : `${value[0]} to ${value[1]}`
    case 'method':
      return value || 'No method name'
    case 'ms2':
      return value ? 'With MS2' : 'Without MS2'
    default:
      return String(value)
  }
}

const day = (ms) => wallTime(ms).slice(0, 10)
const wholeDay = (ms) => ms == null || ms % DAY === 0

/**
 * The time clause in words. Ends on whole days read as the first and the last
 * day it holds; the clause stops before its `to`, which is the day after. Any
 * other reads as its two instants, in UTC.
 */
export const rangeLabel = (filter) => {
  const { from, to } = rangeEnds(filter)
  if (from == null && to == null) return null
  if (wholeDay(from) && wholeDay(to)) {
    if (from == null) return `until ${day(to - DAY)}`
    if (to == null) return `from ${day(from)}`
    return to - from === DAY ? day(from) : `${day(from)} to ${day(to - DAY)}`
  }
  if (from == null) return `before ${wallTime(to)} UTC`
  if (to == null) return `from ${wallTime(from)} UTC`
  return `${wallTime(from)} to ${wallTime(to)} UTC`
}

const mzChip = (clause) => {
  if (clause.covers) return `covers ${clause.covers[0]} to ${clause.covers[1]}`
  if (clause.overlaps) return `overlaps ${clause.overlaps[0]} to ${clause.overlaps[1]}`
  return valueLabel('mz_range', clause.none ? null : clause.rounded)
}

const ms2Chip = (clause) => {
  if (typeof clause.has === 'boolean') return valueLabel('ms2', clause.has)
  const { mz, tolerance, activation_kind, nce } = clause.precursor
  const parts = [`precursor ${mz} ± ${tolerance}`]
  if (activation_kind) parts.push(activation_kind)
  if (nce) parts.push(`NCE ${nce[0]} to ${nce[1]}`)
  return parts.join(', ')
}

// A clause that holds one form is one chip, whole.
const WHOLE = {
  datetime_utc: (filter) => rangeLabel(filter),
  mz_range: (filter) => mzChip(filter.mz_range),
  ms2: (filter) => ms2Chip(filter.ms2)
}

/**
 * The filter as chips, one per value of a list clause and one for each other
 * clause, in the clauses' order. Each says the filter it leaves when it is
 * taken out.
 *
 * @param {object} filter
 * @param {ReturnType<typeof filterNames>} [names]
 * @returns {{id: string, clause: string, label: string, text: string, without: object}[]}
 */
export const filterChips = (filter, names) => {
  const normal = normalizeFilter(filter)
  const chip = (clause, id, text, without) => ({
    id,
    clause,
    label: CLAUSE_LABELS[clause],
    text,
    without
  })
  return CLAUSES.filter((clause) => normal[clause] != null).flatMap((clause) =>
    WHOLE[clause]
      ? [chip(clause, clause, WHOLE[clause](normal), withClause(normal, clause, null))]
      : normal[clause].map((value) =>
          chip(
            clause,
            `${clause}:${value}`,
            valueLabel(clause, value, names),
            toggleValue(normal, clause, value)
          )
        )
  )
}

/** A count of samples in words: `1 sample`, `1,204 samples`. */
export const sampleCount = (count) =>
  `${count.toLocaleString('en-US')} sample${count === 1 ? '' : 's'}`
