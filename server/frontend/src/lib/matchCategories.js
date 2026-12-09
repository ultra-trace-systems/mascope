// What a target match's category means, in one place: the chip's colour
// (BaseMatchTag), the batch chart's symbol (ChartBatchOverview) and the legend
// the help cards show all read it from here, so the three cannot drift apart.
//
// The category is the targeted matcher's split of the match score
// (libraries/match/src/mascope_match/params.py): 2 at or above the probable
// threshold, 1 at or above the possible threshold, 0 below. A probable match is
// the best result there is, so it takes the colour of a good outcome, never an
// alarm's.

export const PROBABLE = 2
export const POSSIBLE = 1
export const BELOW = 0

// The default thresholds of the match parameters (DEFAULT_PROBABLE_MATCH_THRESHOLD
// and DEFAULT_POSSIBLE_MATCH_THRESHOLD in params.py), as the legend states them.
// An ion's own parameters, set in the Match tab, can move them.
export const DEFAULT_THRESHOLDS = Object.freeze({ probable: 0.8, possible: 0.7 })

export const MATCH_CATEGORIES = Object.freeze([
  {
    category: PROBABLE,
    label: 'Probable',
    severity: 'success',
    meaning: (t) => `score at or above ${percent(t.probable)}`
  },
  {
    category: POSSIBLE,
    label: 'Possible',
    severity: 'warn',
    meaning: (t) => `score from ${percent(t.possible)} up to ${percent(t.probable)}`
  },
  {
    category: BELOW,
    label: 'Below',
    severity: 'secondary',
    meaning: (t) => `score under ${percent(t.possible)}`
  }
])

const percent = (value) => `${Math.round(value * 100)} %`

/**
 * The PrimeVue Tag severity of a match chip: probable green, possible amber,
 * below neutral.
 *
 * The colour is the category's alone. The server flags a match "alarming" when
 * its collection is of an alarming type (Targets, the compounds a user is
 * looking for, as against diagnostics and calibrants); that flag is the one
 * reason a chip is emphasised (matchEmphasised), and it changes the weight, not
 * the colour: a red chip would read as an alarm exactly where the result is
 * best, which is what every Targets match would be.
 * @param {number} category - The match category, 0, 1 or 2
 * @returns {string} - The Tag severity
 */
export function matchSeverity(category) {
  const entry = MATCH_CATEGORIES.find((c) => c.category === category)
  return entry ? entry.severity : 'secondary'
}

/**
 * Whether a match chip is drawn emphasised (bold). Nothing but the alarming
 * flag emphasises a chip, and no chip is faded by default.
 * @param {boolean} alarming - Whether the match's collection is alarming
 * @returns {boolean}
 */
export const matchEmphasised = (alarming) => alarming === true

/**
 * The legend of the match chips, as HTML for a help card: one chip per
 * category, drawn as PrimeVue draws a Tag, with what it means.
 * @param {{probable: number, possible: number}} thresholds - The thresholds to state
 * @returns {string} - HTML
 */
export function matchLegendHtml(thresholds = DEFAULT_THRESHOLDS) {
  const rows = MATCH_CATEGORIES.map(
    (c) =>
      `<li><span class="p-tag p-component p-tag-${c.severity}" style="font-size: 11px">` +
      `<span class="p-tag-label">${c.label}</span></span> ${c.meaning(thresholds)}</li>`
  ).join('')
  return (
    `<p>The match score's chip says how good the match is` +
    ` (default thresholds; an ion's match parameters can move them):</p>` +
    `<ul class="match-legend">${rows}</ul>` +
    `<p>A chip in <b>bold</b> is a match of a Targets collection.</p>`
  )
}
