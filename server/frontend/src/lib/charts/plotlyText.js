// Plotly renders a small set of HTML-like tags in every text it draws: titles,
// trace names, tick labels, hover text. A name someone typed has to be escaped
// before it goes into one, so it shows as the text it is.

// These three and no more. Plotly turns only a short list of entities back into
// characters, and the two for quotes are not on it: a name escaped for HTML
// (`escapeHtml` in lib/utils.js) would show `&quot;` on the chart.
const PLOTLY_ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;' }

/** A text as Plotly draws it literally; empty for null and undefined. */
export function escapePlotlyText(value) {
  return String(value ?? '').replace(/[&<>]/g, (char) => PLOTLY_ESCAPES[char])
}

/**
 * A value on a trace's axis, which Plotly writes as a tick label and into the
 * hover when it is text. A number, a boolean and a missing value stay what they
 * are, so the axis keeps its type and its gaps.
 */
export function escapePlotlyValue(value) {
  if (value == null || typeof value === 'number' || typeof value === 'boolean') return value
  return escapePlotlyText(value)
}
