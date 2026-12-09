/**
 * The browser-history side of the address-bar mirror: which change of the
 * location is a step a person can go Back to, and how an entry is written.
 * Free of the stores, so it can be unit tested on its own.
 */
import { LOCATION_LEVELS, levelIds, normalizeLocation } from './schema'

// The levels from the batch down. A step among them is a place; the levels
// above it (workspace, dataset) only lead to one.
const PLACE_LEVELS = LOCATION_LEVELS.slice(LOCATION_LEVELS.findIndex((l) => l.field === 'batch'))

/** How deep a location reaches below the dataset: -1 for no batch, 0 for a batch, ... */
const placeDepth = (loc) => {
  let depth = -1
  PLACE_LEVELS.forEach((level, index) => {
    if (levelIds(loc, level).length > 0) depth = index
  })
  return depth
}

/**
 * Whether going from one location to the next is a new place, a step of its
 * own in the browser's history: another batch, or a level deeper or shallower
 * in it (a sample focused on the batch, the sample closed again). Anything
 * else - another sample in place of the open one, another tab, the ion
 * selection - rewrites the step the reader is on, so Back does not walk
 * through every click.
 *
 * @param {object | null} from - the location the current entry shows
 * @param {object} to - the location to write
 * @returns {boolean}
 */
export const isNewPlace = (from, to) => {
  if (!from) return false
  const a = normalizeLocation(from)
  const b = normalizeLocation(to)
  return a.batch !== b.batch || placeDepth(a) !== placeDepth(b)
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
