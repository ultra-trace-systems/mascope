// How a paired machine describes itself in the Paired machines list.
//
// Two of the four parts are reported by the agent rather than established by
// the server, and both are absent until an agent that reports them has paired
// or uploaded - so the label leaves out what a machine has not said.

/**
 * One line describing a paired machine: what it is, what it watches, what it
 * runs, and when it was last seen.
 *
 * The instrument and the release are labelled rather than dropped into the
 * list bare. Unlabelled they are ambiguous - a machine that reports only one
 * of them renders the same shape either way, and an instrument named `2` is
 * indistinguishable from a version - and they are free text from the machine,
 * so an unlabelled slot lets a value that contains the separator read as
 * extra fields.
 *
 * @param {object} device Device record from `GET /api/auth/devices`.
 * @param {string} serviceLabel Display name of the device's agent service.
 * @param {string} lastSeenLabel Rendered "last seen" phrase.
 * @returns {string} The parts the machine has reported, separated by ` · `.
 */
export function deviceMetaLabel(device, serviceLabel, lastSeenLabel) {
  return [
    serviceLabel,
    device.instrument ? `watching ${device.instrument}` : null,
    device.last_seen_version ? `agent ${device.last_seen_version}` : null,
    lastSeenLabel
  ]
    .filter(Boolean)
    .join(' · ')
}

// Largest unit first: the first one the gap fills at least once is the one said.
const AGO_UNITS = [
  ['day', 86400],
  ['hour', 3600],
  ['minute', 60],
  ['second', 1]
]

/**
 * When a pairing was started, in the browser's time zone and as how long ago.
 *
 * The time is the server's record of the start, not anything the requesting
 * machine said, so the approver can hold it against when they saw the code
 * appear. A pairing started before the server kept the time has none, and
 * reads "unknown" rather than blank.
 *
 * @param {string|null|undefined} startedAt ISO 8601 time from the server.
 * @param {Date} [now] The moment to count back from.
 * @returns {string} e.g. `20/12/2026, 17:45:12 EET (3 minutes ago)`, or `unknown`.
 */
export function pairingStartedLabel(startedAt, now = new Date()) {
  const started = startedAt ? new Date(startedAt) : null
  if (!started || Number.isNaN(started.getTime())) return 'unknown'
  const when = started.toLocaleString(undefined, { timeZoneName: 'short' })
  // Negative is past. A browser clock behind the server's says "in N seconds",
  // which is the truth about the two clocks rather than something to hide.
  const seconds = Math.round((started.getTime() - now.getTime()) / 1000)
  const [unit, size] = AGO_UNITS.find(([, s]) => Math.abs(seconds) >= s) ?? ['second', 1]
  const ago = new Intl.RelativeTimeFormat('en', { numeric: 'auto' }).format(
    Math.trunc(seconds / size),
    unit
  )
  return `${when} (${ago})`
}
