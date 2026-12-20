/**
 * Why a peak has no formula, in the words the views show it in (MAS-1656).
 *
 * A run records one reason from a closed list on every peak it leaves without
 * a formula (`provenance.unexplained`, MAS-1651; the server's
 * `peak_assignments/unexplained.py`). The sample ledger serves it as columns
 * of the slim row (`unexplained`, `unexplained_rule`, `unexplained_refused`,
 * `refused_candidates`), the inspector's detail as the whole record, and the
 * batch ledger as the record its batch peak states (`unexplained`, with
 * `from` and `samples`). This module turns any of them into what the inspector
 * says: one sentence, the closest refused formulas, the next step, and for a
 * run made before the record, that it did not record why.
 *
 * A refused formula is a refused reading, never a suggestion: nothing here
 * gives it a tier, a level or a place in a formula column or a count.
 */

import { num } from '@/lib/formatters'
import { runChemistry } from '@/lib/peakAssignProfiles'

/** The reasons, in the order the ledger's filter lists them. */
export const UNEXPLAINED_REASONS = Object.freeze([
  'no_formula_in_window',
  'every_candidate_refused',
  'past_peak_limit',
  'below_height_limit',
  'search_off',
  'reading_taken_away',
  'cleared_by_hand'
])

/** The reasons a search ran for: it looked, and nothing fitted. */
export const SEARCHED_REASONS = Object.freeze(['no_formula_in_window', 'every_candidate_refused'])

/**
 * Each reason's short name (the ledger's filter chip) and what it means (the
 * chip's hover), in the app's words.
 */
export const REASON_META = Object.freeze({
  search_off: {
    label: 'Search off',
    tooltip:
      'Not searched: the run searched no formula. Its untargeted search was off, as on an ' +
      "arriving sample, or no ionization of the sample's polarity was open."
  },
  below_height_limit: {
    label: 'Under the threshold',
    tooltip: "Not searched: the peak is under the run's peak intensity threshold."
  },
  past_peak_limit: {
    label: 'Past the peak limit',
    tooltip:
      "Not searched: the peak is above the threshold, but the run's limit on untargeted " +
      'peaks left it out.'
  },
  no_formula_in_window: {
    label: 'No formula in the window',
    tooltip: 'Searched: no formula of the opened elements has an ion within the mass window.'
  },
  every_candidate_refused: {
    label: 'Every formula refused',
    tooltip: 'Searched: formulas were found, and a test refused every one.'
  },
  reading_taken_away: {
    label: 'Reading taken away',
    tooltip: 'A reading stood on the peak, and a later step of the run took it away.'
  },
  cleared_by_hand: {
    label: 'Cleared by hand',
    tooltip: "A person's edit of another row took the peak's reading away."
  }
})

/** The steps that take a reading away (`unexplained_rule`), in words. */
const TAKEN_BY = Object.freeze({
  election: 'the election of one reading per peak',
  envelope_claim:
    "its compound's main peak was read as a neighbour's isotope line, which leaves this " +
    'line to no compound',
  judging: 'another step of the judging'
})

/**
 * The tests that refuse a candidate (`refused_by`), each a short name for the
 * list and what it means. The heuristic rules run in this order, so a
 * candidate two would refuse is named after the first.
 */
export const REFUSED_BY = Object.freeze({
  element_ratio: {
    label: 'element ratios',
    tooltip: 'An element ratio no known compound has, such as too much hydrogen for its carbon'
  },
  valence: {
    label: 'valence',
    tooltip: 'Its atoms cannot be bonded into one molecule (the valence rules)'
  },
  senior: {
    label: "Senior's rules",
    tooltip: "Senior's rules on the valences of a molecule's atoms"
  },
  context_ratios: {
    label: 'context ratios',
    tooltip: "An element ratio outside the chemistry context's windows"
  },
  known_chemical_space: {
    label: 'known chemistry',
    tooltip: 'A shape of formula outside the known chemical space'
  },
  required_lines: {
    label: 'missing line',
    tooltip:
      'Scored, and its isotope pattern lacks a line a reading cannot do without: its own ' +
      'or the one its pattern leads with'
  }
})

/**
 * The record a row carries, as one shape, from whichever read served it: the
 * detail's `provenance.unexplained`, the slim row's columns, or a batch
 * peak's `unexplained`. Null where the row records none.
 *
 * @param {object|null} row a ledger or detail row, or a batch ledger row
 * @param {object|null} [provenance] the detail's provenance, where loaded
 * @returns {{reason: string, rule?: string, refused?: number,
 *   refused_candidates?: Array<object>, from?: string,
 *   samples?: Object<string, number>}|null}
 */
export function unexplainedRecord(row, provenance = null) {
  const stored = provenance?.unexplained ?? (isRecord(row?.unexplained) ? row.unexplained : null)
  if (isRecord(stored)) return stored
  const reason = row?.unexplained
  if (!UNEXPLAINED_REASONS.includes(reason)) return null
  return {
    reason,
    rule: row.unexplained_rule ?? undefined,
    refused: row.unexplained_refused ?? undefined,
    refused_candidates: row.refused_candidates ?? undefined
  }
}

function isRecord(value) {
  return (
    value != null &&
    typeof value === 'object' &&
    !Array.isArray(value) &&
    UNEXPLAINED_REASONS.includes(value.reason)
  )
}

/**
 * The reason a row records, for the ledger's filter: the slim row's column or
 * a batch peak's record. Null where it records none.
 *
 * @param {object} row
 * @returns {string|null}
 */
export function reasonOf(row) {
  const value = row?.unexplained
  if (isRecord(value)) return value.reason
  return UNEXPLAINED_REASONS.includes(value) ? value : null
}

/**
 * What a run searched with, as its record keeps it: the element grid and the
 * window of its resolved chemistry, its two limits, and whether its
 * untargeted search was on. Each null where the run recorded none (an import,
 * the batch ledger's derived run).
 *
 * `ceiling` is the cap no limit on untargeted peaks may pass, as the run's
 * search scope records it. `atCeiling` says the ceiling is what limited the
 * run: its limit is unset, as by default, or at the ceiling, so no setting
 * can raise it.
 *
 * @param {object|null} run the run as the runs listing serves it
 * @returns {{elements: ?string, ppm: ?number, threshold: ?number, limit: ?number,
 *   untargeted: ?boolean, ceiling: ?number, atCeiling: boolean}}
 */
export function searchedWith(run) {
  const chemistry = runChemistry(run)
  const recorded = run?.config && typeof run.config === 'object'
  const config = recorded ? run.config : {}
  const number = (value) => (typeof value === 'number' && Number.isFinite(value) ? value : null)
  const limit = number(config.max_untargeted_peaks)
  const ceiling = number(config.search_scope?.ceiling)
  return {
    elements:
      typeof chemistry?.element_ranges === 'string' && chemistry.element_ranges
        ? chemistry.element_ranges
        : null,
    ppm: number(chemistry?.mz_precision_ppm),
    threshold: number(config.peak_intensity_threshold),
    limit,
    untargeted: typeof config.run_untargeted === 'boolean' ? config.run_untargeted : null,
    ceiling,
    atCeiling: Boolean(
      recorded &&
      'max_untargeted_peaks' in config &&
      (limit == null || (ceiling != null && limit >= ceiling))
    )
  }
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

function overWhat({ elements, ppm }) {
  if (elements && ppm != null) return ` over ${elements} within ${ppm} ppm`
  if (elements) return ` over ${elements}`
  if (ppm != null) return ` within ${ppm} ppm`
  return ''
}

/**
 * The one sentence the inspector says of a peak without a formula: searched
 * or not, over which elements and mass window, and how many formulas were
 * refused.
 *
 * @param {object} record from `unexplainedRecord`
 * @param {object} [searched] from `searchedWith`; left out, the sentence names
 *   no element grid, window or limit
 * @returns {string}
 */
export function unexplainedSentence(record, searched = {}) {
  const over = overWhat(searched)
  switch (record.reason) {
    case 'search_off':
      // The run's config says which of the two it was, where it was read.
      if (searched.untargeted === true) {
        return (
          "Not searched: this run's untargeted search was on, but no ionization of the " +
          "sample's polarity was open, so it searched no formula."
        )
      }
      if (searched.untargeted === false) {
        return (
          'Not searched: this run searched no formula. Its untargeted search was off, as on ' +
          'an arriving sample.'
        )
      }
      return (
        'Not searched: this run searched no formula. Its untargeted search was off, as on an ' +
        "arriving sample, or no ionization of the sample's polarity was open."
      )
    case 'below_height_limit':
      return (
        "Not searched: the peak is under the run's peak intensity threshold" +
        (searched.threshold != null ? ` of ${num.peakIntensity.format(searched.threshold)}.` : '.')
      )
    case 'past_peak_limit':
      if (searched.atCeiling) {
        return (
          "Not searched: the peak is above the run's intensity threshold, but the ceiling on " +
          'the untargeted peaks a run searches' +
          (searched.ceiling != null ? `, ${searched.ceiling},` : '') +
          ' left it out.'
        )
      }
      return (
        "Not searched: the peak is above the run's intensity threshold, but its limit" +
        (searched.limit != null ? ` of ${searched.limit}` : '') +
        ' on untargeted peaks left it out.'
      )
    case 'no_formula_in_window':
      return `Searched${over}: no formula of the opened elements has an ion within the window.`
    case 'every_candidate_refused': {
      const n = record.refused
      const found =
        typeof n === 'number' && n > 0
          ? `${plural(n, 'formula was', 'formulas were')} found`
          : 'formulas were found'
      return `Searched${over}: ${found}, and a test refused ${n === 1 ? 'it' : 'every one'}.`
    }
    case 'reading_taken_away': {
      const by = TAKEN_BY[record.rule]
      return `A reading stood on this peak, and a later step of the run took it away${by ? `: ${by}` : ''}.`
    }
    case 'cleared_by_hand':
      return "A person's edit of another row took this peak's reading away."
    default:
      return ''
  }
}

/** What the inspector says of a peak whose run kept no record. */
export const NOT_RECORDED =
  'This run did not record why the peak has no formula. It was made before runs kept the ' +
  'reason, or by another engine; assign the sample again for one.'

/**
 * The closest refused formulas, where the record keeps them, as the list
 * shows them: the formula, its mass error, and the test that refused it.
 * Refused readings: no tier, no level, no evidence.
 *
 * @param {object} record from `unexplainedRecord`
 * @returns {Array<{formula: string, error: string, test: string, testTooltip: string}>}
 */
export function refusedRows(record) {
  const candidates = Array.isArray(record?.refused_candidates) ? record.refused_candidates : []
  return candidates
    .filter((entry) => entry && typeof entry.formula === 'string' && entry.formula)
    .map((entry) => {
      const error = typeof entry.mz_error_ppm === 'number' ? entry.mz_error_ppm : null
      const test = REFUSED_BY[entry.refused_by]
      return {
        formula: entry.formula,
        error: error == null ? '' : `${error > 0 ? '+' : ''}${error.toFixed(1)} ppm`,
        test: test?.label ?? entry.refused_by ?? '',
        testTooltip: test?.tooltip ?? ''
      }
    })
}

/** The heading over the refused formulas, and why it is not a suggestion. */
export const REFUSED_HEADING = 'Refused, not suggestions'
export const REFUSED_TOOLTIP =
  'The formulas the search came closest with on this peak, each with the test that ' +
  'refused it. They are refused readings: none is a formula of this peak, none carries a ' +
  'tier or a level, and none is counted anywhere.'

/**
 * The next step where there is one: a peak the run did not search leads to
 * its limits, one with no formula of the opened elements to the chemistry
 * settings. Null where changing a setting would not reach the peak, and where
 * the run's config does not say that it would:
 * - not searched with the search off: only a run whose config has its
 *   untargeted search off. With it on, no ionization of the sample's polarity
 *   was open, and the switch is no remedy. The batch's settings have no such
 *   switch: its pass is the untargeted search.
 * - past the peak limit: only a run whose limit is set, under the ceiling.
 *   Unset, as by default, or at the ceiling, no setting goes higher.
 *
 * The parts are text, and the controls the user changes, by the labels the
 * settings form gives them (`bold`). `scope` says whose settings they are:
 * the sample's (Assign sample) or the batch's (Assignment settings).
 *
 * @param {object} record from `unexplainedRecord`
 * @param {'sample'|'batch'} [scope]
 * @param {object} [searched] from `searchedWith`: the run's config
 * @returns {{kind: 'search'|'limits'|'chemistry', parts: Array<{text: string, bold?: boolean}>}|null}
 */
export function nextStep(record, scope = 'sample', searched = {}) {
  const again =
    scope === 'batch'
      ? [
          { text: ' in ' },
          { text: 'Assignment settings…', bold: true },
          { text: ' under ' },
          { text: 'Assign batch', bold: true },
          { text: ', then re-assign the batch.' }
        ]
      : [
          { text: ' in ' },
          { text: 'Assign sample', bold: true },
          { text: ', then assign the sample again.' }
        ]
  switch (record?.reason) {
    case 'search_off':
      if (scope === 'batch' || searched.untargeted !== false) return null
      return {
        kind: 'search',
        parts: [{ text: 'Turn on ' }, { text: 'Untargeted search', bold: true }, ...again]
      }
    case 'below_height_limit':
      return {
        kind: 'limits',
        parts: [{ text: 'Lower ' }, { text: 'Peak intensity threshold', bold: true }, ...again]
      }
    case 'past_peak_limit':
      if (searched.limit == null || searched.atCeiling) return null
      return {
        kind: 'limits',
        parts: [{ text: 'Raise ' }, { text: 'Max untargeted peaks', bold: true }, ...again]
      }
    case 'no_formula_in_window':
      return {
        kind: 'chemistry',
        parts: [
          { text: 'Widen the ' },
          { text: 'Formula range', bold: true },
          { text: ' or choose another ' },
          { text: 'Chemistry profile', bold: true },
          ...again
        ]
      }
    default:
      return null
  }
}

/**
 * How many of a batch peak's samples hold each reason, in words:
 * "Its samples: 3 no formula in the window, 1 under the threshold."
 *
 * @param {Object<string, number>|null} samples the record's `samples`
 * @returns {string} '' where it counts none
 */
export function samplesLine(samples) {
  if (!samples || typeof samples !== 'object') return ''
  const parts = UNEXPLAINED_REASONS.filter((reason) => samples[reason] > 0).map(
    (reason) => `${samples[reason]} ${REASON_META[reason].label.toLowerCase()}`
  )
  return parts.length ? `Its samples' runs: ${parts.join(', ')}.` : ''
}

/**
 * What a batch peak that reads nothing says of why, as lines of its Why box:
 * whose result it is, the sentence, its samples' reasons, the closest refused
 * formulas and the next step. [] where it records none.
 *
 * @param {object} row the batch ledger row
 * @returns {Array<string>}
 */
export function batchUnexplainedNotes(row) {
  const record = unexplainedRecord(row)
  if (!record) return []
  const own = record.from === 'batch_search'
  const refused = refusedRows(record)
  const step = nextStep(record, 'batch')
  return [
    `${unexplainedSentence(record)} ${
      own
        ? "That is what the batch's own untargeted search found here."
        : "That is its samples' reason that says the most about what was tried."
    }`,
    samplesLine(record.samples),
    refused.length
      ? `${REFUSED_HEADING}: ${refused
          .map(
            (entry) => `${entry.formula} (${[entry.error, entry.test].filter(Boolean).join(', ')})`
          )
          .join('; ')}.`
      : '',
    step ? step.parts.map((part) => part.text).join('') : ''
  ].filter(Boolean)
}

/** The chip for every peak the run searched and fitted nothing on. */
const SEARCHED_OPTION = Object.freeze({
  value: 'searched',
  label: 'Searched, nothing fitted',
  tooltip:
    'The peaks the run searched and found no formula for: none in the window, or every ' +
    'one refused.',
  reasons: SEARCHED_REASONS
})

const reasonChip = (reason) => ({
  value: reason,
  label: REASON_META[reason].label,
  tooltip: REASON_META[reason].tooltip,
  reasons: [reason]
})

// The filter's order: the searched chip first, then the reasons' own order.
const chipRank = (option) =>
  option.value === SEARCHED_OPTION.value ? -1 : UNEXPLAINED_REASONS.indexOf(option.value)

/**
 * The ledger's reason filter: one chip for the peaks that were searched and
 * fitted nothing, then one per reason some row holds. Each chip's `reasons`
 * are the reasons it keeps.
 *
 * @param {Iterable<string|null>} held the reason of each row
 * @returns {Array<{value: string, label: string, tooltip: string, reasons: string[]}>}
 */
export function reasonFilterOptions(held) {
  const present = new Set([...held].filter(Boolean))
  const options = UNEXPLAINED_REASONS.filter((reason) => present.has(reason)).map(reasonChip)
  if (!SEARCHED_REASONS.some((reason) => present.has(reason))) return options
  return [{ ...SEARCHED_OPTION, reasons: [...SEARCHED_REASONS] }, ...options]
}

/**
 * The filter's chips with the one that is on kept among them, though no row
 * holds its reason any more (another sample, the sample assigned again,
 * another partition): left out, the filter would stay on with no chip lit,
 * and empty the table with nothing in Show to clear it.
 *
 * @param {Array<object>} options from `reasonFilterOptions`
 * @param {?Array<string>} chosen the reasons the filter keeps now
 * @returns {Array<object>} `options`, or a copy with the chosen chip in its place
 */
export function withChosenReason(options, chosen) {
  if (!Array.isArray(chosen) || !chosen.length) return options
  const key = chosen.join('|')
  if (options.some((option) => option.reasons.join('|') === key)) return options
  const kept =
    key === SEARCHED_REASONS.join('|')
      ? { ...SEARCHED_OPTION, reasons: [...SEARCHED_REASONS] }
      : chosen.length === 1 && UNEXPLAINED_REASONS.includes(chosen[0])
        ? reasonChip(chosen[0])
        : null
  if (!kept) return options
  return [...options, kept].sort((a, b) => chipRank(a) - chipRank(b))
}
