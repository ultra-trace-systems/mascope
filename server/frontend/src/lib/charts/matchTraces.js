// The match charts' traces in the colours of the theme in use.
//
// The backend colours each isotope's traces from one list for both themes, as
// it does not know the theme, and sends the matched peak white. So a trace it
// colours carries the index of its isotope among those drawn, `isotope_index`,
// and the highlight carries `matched_peak`; the charts colour those from the
// theme's set in colors.js (docs/dev/frontend_design_system.md, section 3). A
// trace without either key is drawn as it came.

import { toRaw } from 'vue'

import { chartInk, isotopeColour, withAlpha } from './colors.js'

// The fill's opacity under an isotope's line, as the backend sends it.
const FILL_ALPHA = 0.3

/** The colour of a trace's isotope in the theme, or null for a trace with no isotope index. */
export const traceIsotopeColour = (trace, dark) =>
  Number.isInteger(trace?.isotope_index) ? isotopeColour(trace.isotope_index, dark) : null

/**
 * `trace` coloured for the theme: a shallow copy with its line (and fill) in
 * the theme's colour, or the trace itself when it carries neither key. The
 * copy shares the trace's data arrays.
 */
export function themedTrace(trace, dark) {
  const raw = toRaw(trace)
  const colour = traceIsotopeColour(raw, dark)
  if (colour !== null) {
    return {
      ...raw,
      line: { ...raw.line, color: colour },
      ...(raw.fillcolor ? { fillcolor: withAlpha(colour, FILL_ALPHA) } : {})
    }
  }
  if (raw.matched_peak) {
    return { ...raw, line: { ...raw.line, color: chartInk(dark).matchedPeak } }
  }
  return trace
}
