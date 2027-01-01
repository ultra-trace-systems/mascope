import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { peakAssignmentEnabled } from '@/lib/features'

import { useData } from '../data'

// The tab the others fall back to once what they show is gone, and the one a
// page opens on. Every chart tab shows the open batch: Raw files and the
// finder, global lists, are destinations of the navigation sidebar
// (stores/ui/destination.js), not tabs. With no batch open the Batch tab says
// what it waits for.
//
// With peak assignment on, the main area has no chart tabs (MAS-713): the
// ledger, beside the detail column, is the first thing it shows. Its scope
// switch is this store's `active`, `sample` for This sample and `batch` for
// Whole batch (lib/ledger/scope.js), so the rules below are the scope's: a
// batch whose samples load opens on the whole batch, and a sample unfocused
// leaves This sample for it. The location keeps it as it kept the tab.
const DEFAULT_TAB = 'batch'

// Safety cap on how long automatic tab switching stays suppressed after a
// location restore. Normally the location store lifts the suppression itself
// via endHydrate() once the restored chain settles; this only bounds the case
// where that never happens (e.g. the chain never fully converges).
const HYDRATE_MAX_MS = 20000

// How long a tab the user picked by hand is theirs: for this long after the
// pick, a watcher below does not move them to another tab. Long enough for a
// match that was still loading when they picked, short enough that the next
// thing they do moves the tab as always. A tab that can no longer show
// anything is left at once all the same.
export const PICK_GRACE_MS = 5000

// How long a tab a watcher moved to is marked, for its header to flash once.
// The flash itself is `.tab-moved` in src/style.css and lasts as long.
export const MOVED_FLASH_MS = 1500

export const useTab = defineStore('app.ui.tab', () => {
  const active = ref(DEFAULT_TAB)

  // While hydrating a restored location, the automatic tab watchers below stand
  // down so the tab we are restoring is the final word.
  const hydrating = ref(false)
  let hydrateTimer = null

  // The tab the user last picked by hand and when, `{ tab, at }`, or null once
  // that no longer counts. A tab opened by an action elsewhere (Open match, a
  // click on a chart's point) sets `active` and is not a pick.
  let picked = null

  // The tab an automatic switch just moved to, for MOVED_FLASH_MS, else null.
  const moved = ref(null)
  let movedTimer = null

  const data = useData()

  // The tab each tab falls back to once what it shows is gone, or the tab
  // itself when its condition still holds. The watchers below and the end of a
  // hold both read the rules from here, so they live once. A rule only ever
  // leaves a tab: it never moves to Match because something is there. Batch
  // is where a rule leads, and is never left: it is the default.
  const fallback = (tab) => {
    if (tab === 'match' && !data.match.visualized.ion) return DEFAULT_TAB
    if (tab === 'sample' && !data.sample.focused) return DEFAULT_TAB
    return tab
  }

  // An automatic switch: move, and mark the tab so that its header says so.
  const moveTo = (tab) => {
    if (tab === active.value) return
    active.value = tab
    moved.value = tab
    clearTimeout(movedTimer)
    movedTimer = setTimeout(() => (moved.value = null), MOVED_FLASH_MS)
  }

  // Leave the active tab when its condition does not hold: one step, to the
  // default, whose own condition never fails. No pick holds it back: the tab
  // is disabled.
  const leaveStale = () => moveTo(fallback(active.value))

  // Whether the user picked the active tab just now and it still has something
  // to show. A switch skipped for it is not made up for later.
  const pickHolds = () =>
    picked?.tab === active.value &&
    Date.now() - picked.at < PICK_GRACE_MS &&
    fallback(active.value) === active.value

  // When visualized ion unfocused, leave the Match tab (see fallback()). A
  // newly visualized ion brings the Match tab forward in the layout without
  // peak assignment. With it on there is no Match tab: *Open match* shows the
  // match in the detail column in place of the card (MAS-713, MAS-1772), and
  // `active` stays the ledger's scope.
  watch(
    () => data.match.visualized.ion,
    (visualized) => {
      if (hydrating.value) return
      if (!visualized && active.value === 'match') {
        leaveStale()
      } else if (visualized && active.value !== 'sample' && !peakAssignmentEnabled) {
        if (!pickHolds()) moveTo('match')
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
  // Switch to the Batch tab when a focused batch's samples first load (0 -> N):
  // the batch just opened is what the chart tabs show first.
  watch(
    () => data.sample.list.length,
    (length, oldLength) => {
      if (hydrating.value) return
      if (oldLength === 0 && length > 0 && data.batch.focused) {
        if (!pickHolds()) moveTo('batch')
      }
    }
  )

  // End a hold. The watchers stood down during it, and a watcher fires only on
  // a change, so apply their rules once to the state the hold ends on: a tab
  // whose condition went away during the hold is left, any other stays (#3551).
  const endHold = () => {
    clearTimeout(hydrateTimer)
    if (!hydrating.value) return
    hydrating.value = false
    leaveStale()
  }

  return {
    active,
    hydrating,
    moved,
    /**
     * The user picked a tab by hand, on its header or on the ledger's scope
     * switch: open it, and keep the watchers from moving it for PICK_GRACE_MS.
     */
    pick: (tab) => {
      active.value = tab
      picked = { tab, at: Date.now() }
    },
    /**
     * Forget the last pick: the user went to another place since (browser
     * Back, a link), and that place's tab is the newer choice.
     */
    forgetPick: () => {
      picked = null
    },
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
      picked = null
      active.value = tab
      clearTimeout(hydrateTimer)
      hydrateTimer = setTimeout(endHold, HYDRATE_MAX_MS)
    },

    /** Lift the hydrate suppression (chain settled) and apply the tab rules. */
    endHydrate: endHold
  }
})
