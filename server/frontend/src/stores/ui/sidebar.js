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
 *
 * The open sidebar's width is the person's too: WIDTH_DEFAULT_PX unless they
 * drag its edge, between WIDTH_MIN_PX and WIDTH_MAX_PX, and kept in the same
 * entry beside the pin. The rail's flyout takes the same width; the rail
 * itself stays 52px.
 */

export const RAIL_BELOW_PX = 1400
export const SIDEBAR_KEY = 'mascope-sidebar'

export const WIDTH_DEFAULT_PX = 236
export const WIDTH_MIN_PX = 200
export const WIDTH_MAX_PX = 400

const MODES = ['open', 'rail']

/** A width brought into the range, in whole pixels. */
export const clampWidth = (px) => Math.min(WIDTH_MAX_PX, Math.max(WIDTH_MIN_PX, Math.round(px)))

const isWidth = (value) => typeof value === 'number' && Number.isFinite(value)

/** The entry kept in storage, an empty one when there is none or it is not ours. */
const readStored = () => {
  try {
    const stored = JSON.parse(localStorage.getItem(SIDEBAR_KEY))
    return stored ?? {}
  } catch {
    return {}
  }
}

/** The pin kept in storage, or null when there is none or it is not ours. */
const readPin = (stored) => (MODES.includes(stored.pinned) ? stored.pinned : null)

/**
 * The width kept in storage, clamped into the range; the default when there
 * is none (an entry written before the width was kept) or it is no number.
 */
const readWidth = (stored) => (isWidth(stored.width) ? clampWidth(stored.width) : WIDTH_DEFAULT_PX)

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
  const stored = readStored()
  const pinned = ref(readPin(stored))
  /** The open sidebar's width in pixels, also the flyout's. */
  const width = ref(readWidth(stored))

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

  /** A width the person dragged or stepped to, clamped; anything else is ignored. */
  const setWidth = (px) => {
    if (isWidth(px)) width.value = clampWidth(px)
  }
  const resetWidth = () => {
    width.value = WIDTH_DEFAULT_PX
  }

  const openFlyout = () => {
    if (rail.value) flyout.value = true
  }
  const closeFlyout = () => {
    flyout.value = false
  }

  // The entry holds what differs from the defaults, and is gone when nothing does.
  watch([pinned, width], ([pin, px]) => {
    const entry = {}
    if (pin) entry.pinned = pin
    if (px !== WIDTH_DEFAULT_PX) entry.width = px
    if (Object.keys(entry).length) localStorage.setItem(SIDEBAR_KEY, JSON.stringify(entry))
    else localStorage.removeItem(SIDEBAR_KEY)
  })
  // An open sidebar has no flyout to show.
  watch(rail, (isRail) => {
    if (!isRail) flyout.value = false
  })

  return {
    narrow,
    pinned,
    mode,
    rail,
    flyout,
    width,
    setMode,
    toggle,
    setWidth,
    resetWidth,
    openFlyout,
    closeFlyout
  }
})
