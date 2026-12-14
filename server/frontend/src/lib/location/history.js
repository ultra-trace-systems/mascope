/**
 * The browser-history side of the address-bar mirror: which change of the
 * location is a step a person can go Back to, and how an entry is written.
 * Free of the stores, so it can be unit tested on its own.
 */
import { LOCATION_LEVELS, normalizeLocation } from './schema'

/**
 * The levels whose change is a place of its own. Samples count as opened or
 * closed, not by which: another sample in place of the open one rewrites the
 * step. A peak and the ion selection are never a step.
 */
const PLACE_FIELDS = new Set(['workspace', 'dataset', 'batch', 'samples', 'collection'])

/**
 * Whether going from one location to the next is a new place, a step of its
 * own in the browser's history: another workspace, dataset, batch or match
 * collection, or samples opened on the batch or closed again. Anything else
 * rewrites the step the reader is on, so Back does not walk through every
 * click: another sample in place of the open one, a peak, the ion selection,
 * the tab.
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
  return LOCATION_LEVELS.slice(0, depth).some(({ field }) => {
    if (!PLACE_FIELDS.has(field)) return false
    if (field === 'samples') return a.samples.length > 0 !== b.samples.length > 0
    return a[field] !== b[field]
  })
}

/**
 * The part of a location whose levels have loaded: the levels from `depth`
 * down emptied, and the visualization with them when any level is cut. A
 * level still loading holds the place being left (a batch's samples, while
 * another batch's load), so it is not written as part of the new one.
 *
 * @param {object} loc
 * @param {number} depth - the index of the shallowest level still loading
 * @returns {object}
 */
export const loadedPart = (loc, depth) => {
  const cut = normalizeLocation(loc)
  if (depth >= LOCATION_LEVELS.length) return cut
  for (const level of LOCATION_LEVELS.slice(depth)) cut[level.field] = level.multi ? [] : null
  cut.visualizedIon = null
  cut.isotope = null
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
