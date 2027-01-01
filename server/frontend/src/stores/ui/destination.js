import { ref } from 'vue'
import { defineStore } from 'pinia'

import { VALID_DESTINATIONS } from '@/lib/location/schema'

/**
 * What the main area shows: a destination of the navigation sidebar, or the
 * open workspace's batch (null). Raw files, Find samples and Recent are global
 * lists, not views of the open batch, so they take the main area while they
 * are open; picking a batch in the outline goes back to it. The destination is
 * part of the location (lib/location/schema.js), so a reload and a shared link
 * open on it.
 */
export const useDestination = defineStore('app.ui.destination', () => {
  const active = ref(null)

  /** Open a destination; anything but a known one is the open batch. */
  const go = (destination) => {
    active.value = VALID_DESTINATIONS.includes(destination) ? destination : null
  }

  /** Back to the open workspace's batch. */
  const home = () => {
    active.value = null
  }

  return { active, go, home }
})
