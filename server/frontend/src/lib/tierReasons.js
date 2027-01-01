import { formatIsotopeLabel } from '@/lib/chem'

/**
 * Why a committed assignment holds the tier it holds, as its run recorded it.
 *
 * Every row a run commits carries `provenance.tier_reasons`, the list the
 * backend's tiering pass writes (peak_assignments/tiering.py): one
 * `{rule, detail, caps}` per reason, where `detail` is the server's sentence
 * about this row and `caps` says the reason takes the top tier. This module
 * names the rules and says what `caps` did to a row - one place, so no two
 * surfaces word the same reason two ways.
 */

/**
 * Short names for the rules, keyed by what the server writes.
 *
 * A rule this build does not know - a newer rule set, or another engine's own -
 * is shown by its key rather than dropped: the sentence beside it is still the
 * server's, and hiding it would make a capped row read as one nothing capped.
 */
export const TIER_REASON_LABELS = Object.freeze({
  // Where the row's evidence puts it, before any rule: named first.
  evidence_band: 'evidence band',
  // What takes the top tier.
  odd_electron: 'radical neutral',
  oxygen_free_cluster: 'no oxygen to cluster on',
  polyhalide_cluster: 'polyhalide: air or source',
  candidate_density: 'rivals left standing',
  lone_peak: 'one peak only',
  no_line_read: 'no isotope line read',
  context_prior: 'needs corroboration here',
  nox_skeleton: 'organonitrate skeleton',
  persistence_only: 'persistence only',
  absent_line: 'expected isotope absent',
  unresolved_peak: 'peak not separated',
  envelope_neighbour: "a neighbour's isotope line",
  oxygen_lattice: 'oxygen lattice',
  carbon_free: 'carbon-free formula',
  // What an earlier pass of the run took it on, restated in the same list.
  off_calibration: 'off calibration',
  ambiguous_nitrogen: 'ambiguous nitrogen',
  ambiguous_adduct: 'ambiguous adduct',
  minor_channel: 'minor channel only',
  // What a row that kept its tier kept it on.
  corroborated: 'second channel',
  second_line: 'second line',
  series_anchor: 'in a series',
  on_a_list: 'on a list',
  same_ion_settled: 'same ion, settled',
  no_close_rival: 'no close rival',
  not_measured: 'not measured',
  // A grouping the run records, which neither caps nor keeps the tier.
  in_source_fragment: 'possible in-source fragment',
  // A channel that reads the same neutral and does not count as a second one:
  // both peaks are isotope lines of one other neutral. Caps nothing itself.
  shared_isotope_lines: 'channel not counted',
  // Isotope lines the file could not show apart, named and capping nothing.
  unread_line: 'isotope line not read',
  // What a listed compound's row stands on when the batch decided it present:
  // the decision put it at candidate, not its evidence. Caps nothing.
  batch_known_species: "the batch's decision",
  // An isotopologue is judged through its M0, and on its own line.
  inherited_from_owner: 'inherits from its M0',
  envelope_claim: "read as a neighbour's line",
  isotopologue_in_doubt: 'line in doubt',
  isotopologue_untracked: 'off its M0'
})

/**
 * The rules that take a row's top tier, as the tiering pass writes them: each
 * is recorded with `caps` set, wherever it fires. The ledger's slim rows carry
 * their reasons' rules alone (`tier_reason_rules`), with no `caps` beside
 * them, so this is how the ledger's tier chip knows a capping reason stands
 * without the row's detail read. The card reads `caps` off the detail.
 */
export const CAPPING_RULES = Object.freeze([
  'odd_electron',
  'oxygen_free_cluster',
  'polyhalide_cluster',
  'candidate_density',
  'lone_peak',
  'no_line_read',
  'context_prior',
  'nox_skeleton',
  'persistence_only',
  'absent_line',
  'unresolved_peak',
  'envelope_neighbour',
  'oxygen_lattice',
  'carbon_free',
  'off_calibration',
  'ambiguous_nitrogen',
  'ambiguous_adduct',
  'minor_channel',
  // An isotopologue's own: the line the mass gate doubts or found off its M0,
  // and a peak a claim read as a neighbour's line, each capped wherever it is
  // written. Following a capped M0 is not among them: `inherited_from_owner`
  // caps only where its M0 was capped, which its rule alone cannot say.
  'isotopologue_in_doubt',
  'isotopologue_untracked',
  'envelope_claim'
])

/**
 * The capping rules a slim row records, named, in the row's order; empty
 * where none does.
 *
 * @param {Array<string>|null} rules - a row's `tier_reason_rules`
 * @returns {Array<{rule: string, label: string}>}
 */
export function cappingRulesOf(rules) {
  if (!Array.isArray(rules)) return []
  return rules
    .filter((rule) => CAPPING_RULES.includes(rule))
    .map((rule) => ({ rule, label: tierReasonLabel(rule) }))
}

/**
 * The name a rule is shown by.
 *
 * Looked up as an own key rather than by indexing: a record whose rule read
 * "constructor" would otherwise be labelled with a function.
 *
 * @param {string} rule - the rule as the server wrote it
 * @returns {string}
 */
export function tierReasonLabel(rule) {
  if (typeof rule !== 'string' || !rule) return 'unnamed rule'
  return Object.prototype.hasOwnProperty.call(TIER_REASON_LABELS, rule)
    ? TIER_REASON_LABELS[rule]
    : rule.replaceAll('_', ' ')
}

/**
 * The peak a reason names beside its sentence: the neighbour an unresolved
 * peak was not separated from (`neighbour_peak_id`, `neighbour_mz`).
 *
 * @param {object} reason - one entry of `provenance.tier_reasons`
 * @returns {{peakId: string, mz: number}|null}
 */
function neighbourOf(reason) {
  const id = reason.neighbour_peak_id
  const mz = reason.neighbour_mz
  if ((typeof id !== 'string' && typeof id !== 'number') || id === '') return null
  if (typeof mz !== 'number' || !Number.isFinite(mz)) return null
  return { peakId: String(id), mz }
}

/**
 * The reasons a row's provenance carries, named - or an empty list when it
 * carries none, which is a row no tiering pass judged: a run from before the
 * pass, an imported run, a row assigned by hand. A reason that names a
 * neighbouring peak carries it as `neighbour`, and an absent-line reason the
 * isotope line it found missing as `line` ("15N").
 *
 * @param {object|null} provenance - the row's provenance, from the detail fetch
 * @returns {Array<{rule: string|null, label: string, detail: string, caps: boolean,
 *   neighbour?: {peakId: string, mz: number}, line?: string}>}
 */
export function tierReasonsOf(provenance) {
  const reasons = provenance?.tier_reasons
  if (!Array.isArray(reasons)) return []
  return reasons
    .filter((reason) => reason && typeof reason === 'object')
    .map((reason) => {
      const neighbour = neighbourOf(reason)
      return {
        rule: typeof reason.rule === 'string' ? reason.rule : null,
        label: tierReasonLabel(reason.rule),
        detail: typeof reason.detail === 'string' ? reason.detail : '',
        caps: reason.caps === true,
        ...(neighbour ? { neighbour } : {}),
        ...(typeof reason.line === 'string' && reason.line ? { line: reason.line } : {})
      }
    })
}

/**
 * Whether a reason is why the row stands lower than the top tier: a rule that
 * caps it, or the evidence band, which is no rule and never `caps` but is where
 * the row stood before any rule.
 *
 * @param {object} reason - one entry of `tierReasonsOf`
 * @returns {boolean}
 */
export function holdsTierDown(reason) {
  return reason?.caps === true || reason?.rule === 'evidence_band'
}

/**
 * Reasons that neither cap the row nor are what it kept its tier on, each with
 * what its hover says it does.
 */
const NOTES = new Map([
  [
    'in_source_fragment',
    (subject) => `Neither lowers nor supports the tier: a grouping the run records about ${subject}`
  ],
  [
    'shared_isotope_lines',
    (subject) =>
      `Does not lower the tier by itself: ${subject} lacks that channel's support, which the other reasons take into account`
  ],
  [
    'unread_line',
    (subject) =>
      `Does not lower the tier: an isotope line that could not be tested is no evidence against ${subject}`
  ]
])

/**
 * The icon a reason is marked with: a down arrow for one that caps, a dash for
 * one that claims nothing, an elbow for an isotopologue that inherits from its
 * M0 without being taken down, an info mark for a note the run records or a
 * line it could not read, a check for what a row kept its tier on.
 *
 * Capping decides first, including for an isotopologue its M0 took down, so
 * every line that holds a tier down wears the same mark.
 *
 * @param {object} reason - one entry of `tierReasonsOf`
 * @returns {string} a phosphor icon class
 */
export function reasonIcon(reason) {
  if (holdsTierDown(reason)) return 'ph-arrow-down'
  if (reason?.rule === 'not_measured') return 'ph-minus'
  if (reason?.rule === 'inherited_from_owner') return 'ph-arrow-elbow-down-right'
  if (NOTES.has(reason?.rule)) return 'ph-info'
  return 'ph-check'
}

/**
 * What the batch's decision on a listed compound did to the row it was
 * recorded on: it put the row at candidate, which the row's own evidence in
 * this file did not, and the judging after it may have lowered the row since.
 *
 * @param {string} subject - "this row", or "the M0"
 * @param {string} tier - the tier of the row the decision was recorded on
 * @returns {string}
 */
function batchDecisionTooltip(subject, tier) {
  const put = `The batch's decision put ${subject} at candidate`
  if (tier === 'candidate') return `${put}: its own evidence in this file did not`
  if (tier === 'below_assignability') return `${put}, and the tiering that followed lowered it`
  return put
}

/**
 * What a reason did to the row it was recorded on, for its hover text.
 *
 * `caps` records what a rule would take, not what it took: one that fires on a
 * row its evidence already put below candidate changes nothing and still says
 * what it found. So the sentence is read off the row's tier.
 *
 * @param {object} reason - one entry of `tierReasonsOf`
 * @param {string} tier - the tier of the row the reason was recorded on
 * @param {{viaM0?: boolean}} [options] - `viaM0` for a reason read off the M0
 *   of the isotopologue in view, whose tier `tier` then is
 * @returns {string}
 */
export function reasonTooltip(reason, tier, { viaM0 = false } = {}) {
  const subject = viaM0 ? 'the M0' : 'this row'
  let text
  if (reason?.rule === 'evidence_band') {
    // Not a rule that lowered the tier but the floor every rule lowers from.
    text = `Sets ${subject}'s tier: the reasons below can only lower it further`
  } else if (!reason?.caps && reason?.rule === 'batch_known_species') {
    // The decision set the tier, not the evidence; a cap the judging wrote
    // after it is its own line, so this says nothing about one.
    text = batchDecisionTooltip(subject, tier)
  } else if (!reason?.caps && NOTES.has(reason?.rule)) {
    text = NOTES.get(reason.rule)(subject)
  } else if (!reason?.caps) {
    text = `Does not lower the tier: ${subject} keeps the tier its evidence earned`
  } else if (tier === 'candidate') {
    text = `Keeps ${subject} at candidate - it cannot be assigned while this applies`
  } else if (tier === 'below_assignability') {
    text = `Would keep ${subject} at candidate, but its evidence already puts it lower`
  } else {
    text = `Keeps ${subject} at candidate at most`
  }
  return viaM0 ? `${text}. Recorded on the M0, which this isotopologue inherits from.` : text
}

// A share or a percentage the sentence names: "evidence 30%", "21 %".
const PERCENT = /[-+−]?\d+(?:\.\d+)?\s?%/
// A distance in the run's calibration widths: "sits 4.2 widths off".
const WIDTHS = /[-+−]?\d+(?:\.\d+)?\s+widths?\b/
// Rules that turn on a distance in widths, whose sentence may name a share
// beside it: the unresolved peak sits "0.80 widths from a peak ... at 45.0% of
// its height", and the widths decide it.
const DISTANCE_RULES = new Set(['unresolved_peak'])
// A count the sentence opens on: "3 formulas this peak's evidence could not
// separate".
const LEADING_COUNT = /^(\d+)\s+(\w+)/
// A formula: two element symbols or more with a count among them (C3H4O4,
// Br2Cl), so a capitalised word of the sentence never reads as one.
const FORMULA = /\b(?:[A-Z][a-z]?\d*){2,}\b/g

/**
 * The number or the formula a reason turns on, read off the server's
 * sentence, to stand beside the rule's name on the reason's one line: the
 * evidence a band names, the widths an off-calibration row sits off, the count
 * of rivals left standing, the formula a rule read. '' where the sentence
 * names none of them; the sentence itself is one click away.
 *
 * The share first, then the widths, then a count the sentence opens on, then a
 * formula, because a sentence that names a number names it as what it turned
 * on, and a formula it names is usually the row's own. A rule that turns on a
 * distance reads its widths first: the unresolved-peak sentence also names the
 * neighbour's height as a share, and the distance is what decides it.
 *
 * An absent-line reason names the isotope it found missing before its
 * predicted share, "[81Br] at 97.3%", or the share alone where it records no
 * line.
 *
 * @param {object} reason - one entry of `tierReasonsOf`
 * @returns {string}
 */
export function reasonFigure(reason) {
  const detail = typeof reason?.detail === 'string' ? reason.detail : ''
  if (!detail) return ''
  const widths = detail.match(WIDTHS)
  if (widths && DISTANCE_RULES.has(reason.rule)) return widths[0]
  const percent = detail.match(PERCENT)
  const share = percent ? percent[0].replace(/\s/g, '') : ''
  if (reason.rule === 'absent_line' && reason.line) {
    const isotope = formatIsotopeLabel(reason.line)
    return share ? `${isotope} at ${share}` : isotope
  }
  if (share) return share
  if (widths) return widths[0]
  const count = detail.match(LEADING_COUNT)
  if (count) return `${count[1]} ${count[2]}`
  const formula = (detail.match(FORMULA) ?? []).find((token) => /\d/.test(token))
  return formula ?? ''
}
