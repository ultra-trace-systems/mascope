import { ref } from 'vue'
import { defineStore } from 'pinia'

/**
 * Marks the page as out of date when the socket reconnected but the reload
 * that refetches everything was held back, because it would have lost what the
 * user was doing (api/socket.js). BaseStaleBanner then offers the reload, at a
 * moment the user chooses. Only a reload clears the mark.
 */
export const useStale = defineStore('app.stale', () => {
  const flagged = ref(false)

  const flag = () => {
    flagged.value = true
  }

  return { flagged, flag }
})
