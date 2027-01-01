import { ref } from 'vue'
import { defineStore } from 'pinia'

/**
 * The sizes of the dashboard's splitters, in percent.
 *
 * With peak assignment off the open batch is the sample table over the
 * target browser (`rows`) beside the chart tabs (`columns`). With it on, the
 * chemistry-first main area (MAS-713) is the ledger beside the detail column
 * (`main`), right of the sample strip, whose folded or expanded state is
 * stores/ui/sampleStrip.js's.
 *
 * The default of the two column splitters follows the width the splitter has
 * (MAS-158): the left column takes a share of it, held between two pixel
 * widths and never over half (`defaultSplit`). That width is the splitter's
 * own, as `fit` is told it, so what the sidebar and the sample strip take is
 * already out of it. The default is worked out again whenever the width
 * changes, until the person moves the divider: from then on their sizes hold,
 * at any width, and are read back at the next page load. A stored value
 * always wins.
 *
 * This store alone reads and writes the sizes in localStorage. The Splitters
 * take no `stateKey`: PrimeVue would then restore its own copy over the
 * default given here. The keys and their form, an array of percents, are the
 * ones PrimeVue wrote, so sizes stored before the store took over still hold.
 */

export const SPLIT_KEYS = {
  columns: 'mascope-dashboard-split',
  rows: 'mascope-browser-split',
  main: 'mascope-main-split'
}

/**
 * The left column's default: a share of the splitter, between two widths in
 * pixels. The sample table and the collections fit from 420px, and the widest
 * table under them, a collection's ions, at 670px. The ledger, which is 24px
 * narrower than its column, fits its rows from 492px, the menu button at their
 * end included (MAS-157), and shows its every column past 1060px
 * (lib/ledger/narrow.css, MAS-1791).
 */
export const LEFT_COLUMN = {
  columns: { min: 420, share: 0.41, max: 670 },
  main: { min: 520, share: 0.42, max: 1090 }
}

/** The default sizes, in percent, of a column splitter `width` pixels wide. */
export const defaultSplit = (width, { min, share, max } = LEFT_COLUMN.main) => {
  const left = Math.min(max, Math.max(min, width * share), width / 2)
  const percent = (100 * left) / width
  return [percent, 100 - percent]
}

const isSizes = (value) =>
  Array.isArray(value) && value.length === 2 && value.every((size) => Number.isFinite(size))

/** The sizes kept in storage, or null when there are none or they are not ours. */
const readStored = (key) => {
  try {
    const stored = JSON.parse(localStorage.getItem(key))
    return isSizes(stored) ? stored : null
  } catch {
    return null
  }
}

export const useSplit = defineStore('app.ui.split', () => {
  const stored = Object.fromEntries(
    Object.entries(SPLIT_KEYS).map(([name, key]) => [name, readStored(key)])
  )
  // Until a column splitter is measured, its share.
  const initial = ({ share }) => [100 * share, 100 - 100 * share]
  const sizes = {
    columns: ref(stored.columns ?? initial(LEFT_COLUMN.columns)),
    rows: ref(stored.rows ?? [50, 50]),
    main: ref(stored.main ?? initial(LEFT_COLUMN.main))
  }
  const moved = new Set(Object.keys(stored).filter((name) => stored[name]))

  /**
   * The width a column splitter has now: its default follows, unless the
   * person moved its divider. A splitter that is hidden has no width.
   */
  const fit = (name, width) => {
    if (moved.has(name) || !(width > 0)) return
    sizes[name].value = defaultSplit(width, LEFT_COLUMN[name])
  }

  /**
   * The sizes a divider was left at, kept. The same sizes again are no move:
   * PrimeVue ends a resize on a plain click and on any key let go over the
   * divider, the Tab that reached it included.
   */
  const keep = (name, next) => {
    if (next.every((size, i) => size === sizes[name].value[i])) return
    moved.add(name)
    sizes[name].value = [...next]
    try {
      localStorage.setItem(SPLIT_KEYS[name], JSON.stringify(next))
    } catch {
      // Storage refused (quota, private mode): the sizes hold for the session.
    }
  }

  return { ...sizes, fit, keep }
})
