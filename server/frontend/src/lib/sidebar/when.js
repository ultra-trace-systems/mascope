/**
 * Times as the app writes them: `YYYY-MM-DD HH:MM` in the browser's zone, as
 * the sample table writes its dates, without the seconds; and how long ago,
 * for a list ordered by recency.
 */

const pad = (n) => String(n).padStart(2, '0')

/** `2026-12-17 12:47` for a time, in the browser's zone; '' for none. */
export const dateTime = (time) => {
  const date = new Date(time)
  if (!time || Number.isNaN(date.getTime())) return ''
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}`
  )
}

const MINUTE = 60 * 1000
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR
const relative = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
// The local date of a time, as a count of days.
const dayNumber = (date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / DAY

/**
 * How long ago a time was: "just now", "5 minutes ago", "3 hours ago",
 * "yesterday", "4 days ago". A week or more ago, or in the future (another
 * clock), it is the time itself, as `dateTime` writes it.
 *
 * @param {string|number|Date} time
 * @param {number} [now] - milliseconds since the epoch
 */
export const ago = (time, now = Date.now()) => {
  const date = new Date(time)
  if (!time || Number.isNaN(date.getTime())) return ''
  const elapsed = now - date.getTime()
  if (elapsed < 0 || elapsed >= 7 * DAY) return dateTime(time)
  if (elapsed < MINUTE) return 'just now'
  if (elapsed < HOUR) return relative.format(-Math.floor(elapsed / MINUTE), 'minute')
  // By calendar day from here on: 23:50 yesterday is yesterday at 00:10. The
  // days are counted on the dates, so a day of 23 or 25 hours counts as one.
  const days = dayNumber(new Date(now)) - dayNumber(date)
  if (days <= 0) return relative.format(-Math.floor(elapsed / HOUR), 'hour')
  return relative.format(-days, 'day')
}
