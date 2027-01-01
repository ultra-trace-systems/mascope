/**
 * The browser-history side of the address-bar mirror: which change of the
 * location is a step a person can go Back to, and how an entry is written.
 * Free of the stores, so it can be unit tested on its own.
 */
import { LOCATION_LEVELS, normalizeLocation } from './schema'

/**
 * The levels whose change is a place of its own. Samples count as opened or
 * closed, not by which: another sample in place of the open one rewrites the
 * step. A peak counts only as another one in place of the focused one, in the
 * same samples. The ion selection is never a step.
 */
const PLACE_FIELDS = new Set(['workspace', 'dataset', 'batch', 'samples', 'peak', 'collection'])

const sameSamples = (a, b) =>
  a.samples.length === b.samples.length && a.samples.every((id, i) => id === b.samples[i])

// The batch peak's card belongs to the batch: it is read only while the batch
// level has loaded, and cut with it.
const BATCH_DEPTH = LOCATION_LEVELS.findIndex((level) => level.field === 'batch')

// Another batch peak's card in place of the open one, in the same samples.
// Opening the first card and closing it are no step. Another batch is a step
// of its own whatever the card.
const anotherCard = (a, b) =>
  a.batchPeak != null && b.batchPeak != null && a.batchPeak !== b.batchPeak && sameSamples(a, b)

/**
 * Whether going from one location to the next is a new place, a step of its
 * own in the browser's history: another of the sidebar's destinations (Raw
 * files, Find samples, Recent, or back to the batch), another workspace,
 * dataset, batch or match collection, samples opened on the batch or closed
 * again, another peak in place of the focused one in the same samples, or
 * another batch peak's card in place of the open one in the same batch and
 * samples.
 * Anything else rewrites the step the reader is on, so Back does not walk
 * through every click: another sample in place of the open one (with the peak
 * the focus follow carries into it, which lands only after the counterpart
 * read), the first peak focused or the peak cleared, the first batch peak's
 * card opened or the card closed, the ion selection, the tab, the finder's
 * filter.
 *
 * `depth` limits the comparison to the levels above it, in chain order: the
 * levels from it down were still loading when one of the two was read, so
 * what they held then was the place being left, not this one.
 *
 * @param {object | null} from - the location the current entry shows
 * @param {object} to - the location to write
 * @param {{ depth?: number }} [options]
 * @returns {boolean}
 */
export const isNewPlace = (from, to, { depth = LOCATION_LEVELS.length } = {}) => {
  if (!from) return false
  const a = normalizeLocation(from)
  const b = normalizeLocation(to)
  // A destination is set at once, never loaded, so `depth` does not reach it.
  if (a.destination !== b.destination) return true
  const levelStep = LOCATION_LEVELS.slice(0, depth).some(({ field }) => {
    if (!PLACE_FIELDS.has(field)) return false
    if (field === 'samples') return a.samples.length > 0 !== b.samples.length > 0
    if (field === 'peak') {
      return a.peak != null && b.peak != null && a.peak !== b.peak && sameSamples(a, b)
    }
    return a[field] !== b[field]
  })
  return levelStep || (depth > BATCH_DEPTH && anotherCard(a, b))
}

/**
 * The part of a location whose levels have loaded: the levels from `depth`
 * down emptied, the visualization with them when any level is cut, and the
 * batch peak's card when the batch level is. A level still loading holds the
 * place being left (a batch's samples, while another batch's load), so it is
 * not written as part of the new one.
 *
 * @param {object} loc
 * @param {number} depth - the index of the shallowest level still loading
 * @returns {object}
 */
export const loadedPart = (loc, depth) => {
  const cut = normalizeLocation(loc)
  if (depth >= LOCATION_LEVELS.length) return cut
  for (const level of LOCATION_LEVELS.slice(depth)) cut[level.field] = level.multi ? [] : null
  // The window is a span of the batch: it goes when the batch is still loading.
  if (!cut.batch) cut.window = null
  cut.visualizedIon = null
  cut.isotope = null
  if (depth <= BATCH_DEPTH) cut.batchPeak = null
  return cut
}

/**
 * Write a URL into the browser's history: a new entry (`push`) or the current
 * one. vue-router keeps its own fields in `history.state` and reads them on
 * popstate, so an entry carries them: a pushed one continues the router's
 * bookkeeping one position on, a rewritten one keeps every field it had
 * (another store's mark included) and updates where it points.
 *
 * @param {string} url - path, query and hash
 * @param {{ push?: boolean }} [options]
 */
export const writeEntry = (url, { push = false } = {}) => {
  const state = window.history.state ?? {}
  if (push) {
    window.history.replaceState({ ...state, forward: url }, '')
    window.history.pushState(
      {
        back: state.current ?? null,
        current: url,
        forward: null,
        replaced: false,
        scroll: null,
        position: (state.position ?? 0) + 1
      },
      '',
      url
    )
  } else {
    window.history.replaceState({ ...state, current: url }, '', url)
  }
}
