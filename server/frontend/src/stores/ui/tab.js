import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { useData } from '../data'

const DEFAULT_TAB = 'raw files'

// Safety cap on how long automatic tab switching stays suppressed after a
// location restore. Normally the location store lifts the suppression itself
// via endHydrate() once the restored chain settles; this only bounds the case
// where that never happens (e.g. the chain never fully converges).
const HYDRATE_MAX_MS = 20000

export const useTab = defineStore('app.ui.tab', () => {
  const active = ref(DEFAULT_TAB)

  // While hydrating a restored location, the automatic tab watchers below stand
  // down so the tab we are restoring is the final word.
  const hydrating = ref(false)
  let hydrateTimer = null

  const data = useData()

  // The tab each tab falls back to once what it shows is gone, or the tab
  // itself when its condition still holds. The watchers below and the end of a
  // hold both read the rules from here, so they live once. A rule only ever
  // leaves a tab: it never moves to Match or Batch because something is there.
  //
  // `holdEnd` reads a sample list that is still loading as not gone. Ending a
  // hold does not wait for the batch's samples: settle() ends it once the
  // batch is focused, while the list may still be [] with its load pending.
  // Reading that as empty would send a restored Batch tab to the default and
  // the 0 -> N watcher back to Batch. If the load then comes back empty, the
  // tab stays on an empty Batch, as it did before the hold applied the rules.
  // The watchers keep the plain rule: the length watcher fires on the loaded
  // list, never on a pending one.
  const fallback = (tab, { holdEnd = false } = {}) => {
    if (tab === 'match' && !data.match.visualized.ion) {
      return data.batch.focused ? 'batch' : DEFAULT_TAB
    }
    if (tab === 'sample' && !data.sample.focused) return 'batch'
    if (tab === 'batch') {
      const noSamples = !data.sample.list.length && !(holdEnd && data.sample.pending)
      if (noSamples || !data.batch.focused) return DEFAULT_TAB
    }
    return tab
  }

  // Leave the active tab when its condition does not hold. A watcher takes one
  // step: a later change fires the next watcher, e.g. samples loading into a
  // focused batch. At the end of a hold no such change is coming for what
  // happened during it, so the fallback is followed until a tab holds (Sample
  // falls back to Batch, which may have no batch focused); no chain is longer
  // than two steps.
  // `follow` is set at the end of a hold only, and also reads the rules as
  // fallback()'s `holdEnd` does.
  const leaveStale = ({ follow = false } = {}) => {
    const step = (tab) => fallback(tab, { holdEnd: follow })
    let tab = step(active.value)
    if (follow) for (let next = step(tab); next !== tab; next = step(tab)) tab = next
    active.value = tab
  }

  // When visualized ion unfocused, leave the Match tab (see fallback()).
  // Runs whatever the peak_assignment flag says: the Match tab is always
  // rendered, so visualizing an ion always has somewhere to go.
  watch(
    () => data.match.visualized.ion,
    (visualized) => {
      if (hydrating.value) return
      if (!visualized && active.value === 'match') {
        leaveStale()
      } else if (visualized && active.value !== 'sample') {
        active.value = 'match'
      }
    }
  )

  // Leave the Sample tab when the sample is unfocused
  watch(
    () => data.sample.focused,
    (sample) => {
      if (hydrating.value) return
      if (!sample && active.value === 'sample') leaveStale()
    }
  )
  // Switch to batch tab when samples INITIALLY loaded (0 → N) AND batch focused
  // Leave batch tab when samples become empty
  watch(
    () => data.sample.list.length,
    (length, oldLength) => {
      if (hydrating.value) return
      if (oldLength === 0 && length > 0 && data.batch.focused) {
        active.value = 'batch'
      } else if (length === 0 && active.value === 'batch') {
        leaveStale()
      }
    }
  )

  // Leave the Batch tab when the batch is unfocused
  watch(
    () => data.batch.focused,
    (focused) => {
      if (hydrating.value) return
      if (!focused && active.value === 'batch') leaveStale()
    }
  )

  // End a hold. The watchers stood down during it, and a watcher fires only on
  // a change, so apply their rules once to the state the hold ends on: a tab
  // whose condition went away during the hold is left, any other stays (#3551).
  const endHold = () => {
    clearTimeout(hydrateTimer)
    if (!hydrating.value) return
    hydrating.value = false
    leaveStale({ follow: true })
  }

  return {
    active,
    hydrating,
    default: () => {
      active.value = DEFAULT_TAB
    },
    /**
     * Restore a tab as part of a location apply: set it and suppress automatic
     * tab switching so streaming data does not move it away. The location store
     * calls endHydrate() once the chain settles; the timer is only a safety cap.
     */
    hydrate: (tab) => {
      if (!tab) return
      hydrating.value = true
      active.value = tab
      clearTimeout(hydrateTimer)
      hydrateTimer = setTimeout(endHold, HYDRATE_MAX_MS)
    },

    /** Lift the hydrate suppression (chain settled) and apply the tab rules. */
    endHydrate: endHold
  }
})
