// What a target match's category means, in one place: the chip's colour
// (BaseMatchTag), the batch chart's symbol (ChartBatchOverview) and the legend
// the help cards show all read it from here, so the three cannot drift apart.
//
// The category is the targeted matcher's split of the match score
// (libraries/match/src/mascope_match/params.py): 2 at or above the probable
// threshold, 1 at or above the possible threshold, 0 below. The colour says how
// confident the match is and nothing else, on every list, in the colours the
// assignment tiers take (lib/tiers.js): a probable match is green as an
// assigned peak is. Whether a match is bad news is not the colour's to say: a
// Screening collection, which lists compounds that should not be present, marks
// its matches with an alarm of their own (matchAlarm), so green never means "all
// clear" on one list and "found" on the next.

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
 * below neutral. The colour is the category's alone, alarm or not.
 * @param {number} category - The match category, 0, 1 or 2
 * @returns {string} - The Tag severity
 */
export function matchSeverity(category) {
  const entry = MATCH_CATEGORIES.find((c) => c.category === category)
  return entry ? entry.severity : 'secondary'
}

// The alarm mark: an icon, so it is read by its shape and not only by a red that
// sits beside a green, and red because red means nothing else on a chip.
export const ALARM_ICON = 'ph ph-siren'
export const ALARM_COLOR = 'var(--p-red-500)'
export const ALARM_TEXT = 'Alarm: a match of a Screening collection'

/**
 * Whether a match chip carries the alarm mark: a match of an alarming
 * collection at or above the possible threshold.
 *
 * The server flags a match "alarming" when it is one of a Screening collection
 * (alarmCollectionTypes in lib/constants.js), whose compounds should not be
 * present at all; a Targets collection's match is a finding and never alarms.
 * Below the possible threshold nothing was found, so nothing alarms; the chip's
 * colour still says how confident the match is.
 * @param {number} category - The match category, 0, 1 or 2
 * @param {boolean} alarming - The match's alarming flag, as the server sent it
 * @returns {boolean}
 */
export const matchAlarm = (category, alarming) => alarming === true && category >= POSSIBLE

/**
 * The legend of the match chips, as HTML for a help card: one chip per
 * category, drawn as PrimeVue draws a Tag, with what it means, and the alarm
 * mark where the list it explains can carry one.
 * @param {object} [options]
 * @param {{probable: number, possible: number}} [options.thresholds] - The thresholds to state
 * @param {boolean} [options.alarms] - Whether the list holds a Screening collection's matches
 * @returns {string} - HTML
 */
export function matchLegendHtml({ thresholds = DEFAULT_THRESHOLDS, alarms = false } = {}) {
  const rows = MATCH_CATEGORIES.map(
    (c) =>
      `<li><span class="p-tag p-component p-tag-${c.severity}" style="font-size: 11px">` +
      `<span class="p-tag-label">${c.label}</span></span> ${c.meaning(thresholds)}</li>`
  ).join('')
  const alarm = alarms
    ? `<p class="match-legend-alarm"><span class="pi ${ALARM_ICON}" style="color: ${ALARM_COLOR}"` +
      ` aria-label="Alarm"></span> on a chip is an alarm: a compound of a Screening` +
      ` collection matched at the possible threshold or above. The colour still says` +
      ` how confident the match is.</p>`
    : ''
  return (
    `<p>The match score's chip says how good the match is` +
    ` (default thresholds; an ion's match parameters can move them):</p>` +
    `<ul class="match-legend">${rows}</ul>` +
    alarm
  )
}
