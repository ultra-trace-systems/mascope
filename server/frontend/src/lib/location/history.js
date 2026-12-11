/**
 * The browser-history side of the address-bar mirror: which change of the
 * location is a step a person can go Back to, and how an entry is written.
 * Free of the stores, so it can be unit tested on its own.
 */
import { normalizeLocation } from './schema'

/**
 * Whether going from one location to the next is a new place, a step of its
 * own in the browser's history: another batch, or samples opened on the batch
 * or closed again. Anything else rewrites the step the reader is on, so Back
 * does not walk through every click: another sample in place of the open one,
 * a peak, the match collection and its ions, the tab.
 *
 * The place is read from the batch and the sample level alone. The levels
 * below them are no chain of their own: the match collection loads at batch
 * level and is kept, and its ions are selected with it, whether a sample is
 * open or not. A depth taken over every level would see a collection's ions
 * as the deepest level both with and without a sample, and miss the step.
 *
 * @param {object | null} from - the location the current entry shows
 * @param {object} to - the location to write
 * @returns {boolean}
 */
export const isNewPlace = (from, to) => {
  if (!from) return false
  const a = normalizeLocation(from)
  const b = normalizeLocation(to)
  return a.batch !== b.batch || a.samples.length > 0 !== b.samples.length > 0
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
