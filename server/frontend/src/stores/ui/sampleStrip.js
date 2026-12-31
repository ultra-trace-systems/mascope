import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

/**
 * The sample strip of the chemistry-first main area (MAS-713): the open
 * batch's sample table folded to a 30px strip on the main area's left edge,
 * or expanded in place to the table
 * (docs/dev/frontend_design_system.md, section 9).
 *
 * Folded by default, so the ledger is the first thing the main area shows.
 * Whether it is expanded is kept in this browser beside the splitters' sizes
 * (stores/ui/split.js) and the sidebar's pin, and read back at the next page
 * load. A stored value this store does not know reads as folded.
 */

export const SAMPLE_STRIP_KEY = 'mascope-sample-strip'

/** Whether the strip was left expanded, as stored. */
const readExpanded = () => {
  try {
    return JSON.parse(localStorage.getItem(SAMPLE_STRIP_KEY))?.expanded === true
  } catch {
    return false
  }
}

export const useSampleStrip = defineStore('app.ui.sampleStrip', () => {
  const expanded = ref(readExpanded())

  const expand = () => {
    expanded.value = true
  }
  const fold = () => {
    expanded.value = false
  }
  const toggle = () => {
    expanded.value = !expanded.value
  }

  watch(expanded, (value) => {
    try {
      localStorage.setItem(SAMPLE_STRIP_KEY, JSON.stringify({ expanded: value }))
    } catch {
      // Storage refused (quota, private mode): the choice holds for the session.
    }
  })

  return { expanded, expand, fold, toggle }
})
