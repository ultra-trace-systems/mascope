import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

/**
 * The navigation sidebar's shape: open beside the main area, or folded to an
 * icon rail with the outline as a flyout over it
 * (docs/dev/frontend_design_system.md, section 9).
 *
 * Below RAIL_BELOW_PX of viewport width the sidebar is a rail by itself, so
 * the main area keeps its width on a small screen. The person can pin it
 * open, or fold it, at any width: the pin is kept in this browser beside the
 * splitters' sizes (stores/ui/split.js) and read back with them at the next
 * page load. A pin that matches what the width would give anyway is no pin:
 * the sidebar follows the width again from there.
 */

export const RAIL_BELOW_PX = 1400
export const SIDEBAR_KEY = 'mascope-sidebar'

const MODES = ['open', 'rail']

/** The pin kept in storage, or null when there is none or it is not ours. */
const readPin = () => {
  try {
    const stored = JSON.parse(localStorage.getItem(SIDEBAR_KEY))
    return MODES.includes(stored?.pinned) ? stored.pinned : null
  } catch {
    return null
  }
}

/**
 * Whether the viewport is narrower than RAIL_BELOW_PX, kept up to date: a
 * media query where the browser has one, the window's width otherwise.
 */
const useNarrow = () => {
  const query = `(max-width: ${RAIL_BELOW_PX - 0.02}px)`
  const media = typeof window.matchMedia === 'function' ? window.matchMedia(query) : null
  const narrow = ref(media ? media.matches : window.innerWidth < RAIL_BELOW_PX)
  if (media?.addEventListener) {
    media.addEventListener('change', (event) => (narrow.value = event.matches))
  } else {
    window.addEventListener('resize', () => (narrow.value = window.innerWidth < RAIL_BELOW_PX))
  }
  return narrow
}

export const useSidebar = defineStore('app.ui.sidebar', () => {
  const narrow = useNarrow()
  const pinned = ref(readPin())

  /** What the width alone would give. */
  const auto = computed(() => (narrow.value ? 'rail' : 'open'))
  /** 'open' or 'rail': the pin, else what the width gives. */
  const mode = computed(() => pinned.value ?? auto.value)
  const rail = computed(() => mode.value === 'rail')

  /** Whether the outline is out as a flyout over the main area (rail only). */
  const flyout = ref(false)

  /** Open the sidebar, or fold it to the rail, at any width. */
  const setMode = (next) => {
    if (!MODES.includes(next)) return
    pinned.value = next === auto.value ? null : next
  }
  const toggle = () => setMode(rail.value ? 'open' : 'rail')

  const openFlyout = () => {
    if (rail.value) flyout.value = true
  }
  const closeFlyout = () => {
    flyout.value = false
  }

  watch(pinned, (value) => {
    if (value) localStorage.setItem(SIDEBAR_KEY, JSON.stringify({ pinned: value }))
    else localStorage.removeItem(SIDEBAR_KEY)
  })
  // An open sidebar has no flyout to show.
  watch(rail, (isRail) => {
    if (!isRail) flyout.value = false
  })

  return { narrow, pinned, mode, rail, flyout, setMode, toggle, openFlyout, closeFlyout }
})
