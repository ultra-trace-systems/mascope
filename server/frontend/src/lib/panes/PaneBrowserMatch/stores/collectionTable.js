import { ref } from 'vue'
import { defineStore } from 'pinia'

// How long the table's flash lasts: as long as the `.tab-moved` animation
// (src/style.css), which it shares with the tabs.
const FLASH_MS = 1500

/**
 * The way to the target collection table from elsewhere on the page: the batch
 * chart's prompt asks for a collection, and its button calls `focusTable`. The
 * table (MatchCollectionTable) answers each request by taking the keyboard
 * focus, and flashes as a tab the app moved to does, since a focus given by a
 * mouse click draws no ring.
 */
export const useCollectionTable = defineStore('browser.match.collection.table', () => {
  // How many times the table was asked for: a count, so that asking again
  // while it is already in focus is a change too.
  const requests = ref(0)
  const flashing = ref(false)
  let flashTimer = null

  function focusTable() {
    requests.value++
    flashing.value = true
    clearTimeout(flashTimer)
    flashTimer = setTimeout(() => (flashing.value = false), FLASH_MS)
  }

  return { requests, flashing, focusTable }
})
