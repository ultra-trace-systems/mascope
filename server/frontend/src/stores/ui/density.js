import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

/**
 * The density setting: Comfortable or Compact, chosen in the settings pane
 * and kept in this browser beside the theme
 * (docs/dev/frontend_design_system.md, section 2).
 *
 * The store writes it as `data-density` on `html`, and `style.css` does the
 * rest: under `compact` a table or an input takes the cell and field padding
 * of the next PrimeVue size down. The type scale is the same in both.
 *
 * A virtual scroller slices its rows by a fixed height, so a table that
 * scrolls virtually asks `rowHeight` for its item size rather than writing
 * the comfortable figure alone: the compact row is shorter by the padding
 * `style.css` takes off it.
 */

export const DENSITY_KEY = 'mascope-density'
export const DEFAULT_DENSITY = 'comfortable'

/** The two densities, in the switch's order. */
export const DENSITY_OPTIONS = [
  { label: 'Comfortable', value: 'comfortable' },
  { label: 'Compact', value: 'compact' }
]

// The root font size, px: `html, body` in style.css. The paddings below are
// rem, and a row height is px.
const ROOT_PX = 13

/**
 * A table cell's vertical padding, rem, per side, by the table's PrimeVue
 * size: Aura's 0.75rem for the default size and 0.375rem for the small one,
 * and the 0.125rem `style.css` gives a small table in compact. Compact takes
 * each table one step down this list. Kept equal to Aura's tokens and to
 * style.css by `tests/unit/stores/ui/density.spec.js`.
 */
export const CELL_Y_REM = { default: 0.75, small: 0.375, compactSmall: 0.125 }

/** px a row loses in compact, by the table's size: the two sides' padding. */
export const COMPACT_ROW_SAVING_PX = {
  default: 2 * (CELL_Y_REM.default - CELL_Y_REM.small) * ROOT_PX,
  small: 2 * (CELL_Y_REM.small - CELL_Y_REM.compactSmall) * ROOT_PX
}

const known = (value) => DENSITY_OPTIONS.some((option) => option.value === value)

/** Set the attribute `style.css` keys on. */
export function applyDensity(value) {
  document.documentElement.dataset.density = value
}

export const useDensity = defineStore('app.ui.density', () => {
  const stored = localStorage.getItem(DENSITY_KEY)
  const mode = ref(known(stored) ? stored : DEFAULT_DENSITY)
  applyDensity(mode.value)

  watch(mode, (value) => {
    // An unknown value from a caller is not carried into the page or kept.
    const next = known(value) ? value : DEFAULT_DENSITY
    if (next !== value) {
      mode.value = next
      return
    }
    applyDensity(next)
    localStorage.setItem(DENSITY_KEY, next)
  })

  const compact = computed(() => mode.value === 'compact')

  /**
   * The item size a table's virtual scroller takes: its row height in
   * comfortable, measured, less the padding compact takes off a table of
   * that size (`small` or `default`, as its DataTable's `size`).
   */
  function rowHeight(comfortablePx, size = 'small') {
    if (!compact.value) return comfortablePx
    const saving = COMPACT_ROW_SAVING_PX[size]
    if (saving === undefined) throw new Error(`rowHeight: unknown table size ${size}`)
    return comfortablePx - saving
  }

  return { mode, compact, options: DENSITY_OPTIONS, rowHeight }
})
