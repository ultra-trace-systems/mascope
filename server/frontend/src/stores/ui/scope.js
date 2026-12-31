import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { VALID_DESTINATIONS } from '@/lib/location/schema'
import { inWindow, normalizeWindow } from '@/lib/scope/window'

import { useBatch } from '../data/modules/batch'
import { useSample } from '../data/modules/sample'
import { useDestination } from './destination'

/**
 * The scope of the batch view: the whole open batch, or a window inside it
 * (docs/dev/time_scopes.md, sections 4.1 and 4.5). The scope strip sets it by
 * brushing its coverage strip; the sample list (the sample store's `inScope`),
 * the batch ledger and the batch charts read it. It is part of the location (lib/location/schema.js), so a
 * reload, a shared link and the address bar carry it, and it is kept in this
 * browser as the stores keep their selections, for a tab opened without a
 * link.
 *
 * The window is held with the batch it was brushed on, and is the scope only
 * while that batch is open: opening another batch leaves it behind.
 */

export const SCOPE_KEY = 'mascope-scope-window'

/**
 * The range presets of the strip, which belong to Explore: until it ships they
 * are drawn disabled. Each names the range it would hand Explore, with the
 * batch's instruments and modes as the rest of the scope (section 4.6 of the
 * note): a trailing duration, a range to pick, or the live present.
 */
export const RANGE_PRESETS = [
  { value: '30m', label: '30 min', range: { kind: 'range', last: 'PT30M' } },
  { value: '24h', label: '24 h', range: { kind: 'range', last: 'P1D' } },
  { value: '7d', label: '7 d', range: { kind: 'range', last: 'P7D' } },
  { value: '30d', label: '30 d', range: { kind: 'range', last: 'P30D' } },
  { value: '6mo', label: '6 mo', range: { kind: 'range', last: 'P6M' } },
  { value: 'custom', label: 'Custom', range: { kind: 'range' } },
  { value: 'now', label: 'Now', range: { kind: 'now' } }
]

/** Whether Explore is one of the sidebar's destinations yet. */
export const exploreAvailable = () => VALID_DESTINATIONS.includes('explore')

/** The kept window, `{batch, t0, t1}`, or null when there is none or it is not ours. */
const readStored = () => {
  try {
    const stored = JSON.parse(localStorage.getItem(SCOPE_KEY))
    const span = normalizeWindow(stored)
    return span && typeof stored.batch === 'string' && stored.batch
      ? { batch: stored.batch, ...span }
      : null
  } catch {
    return null
  }
}

export const useScope = defineStore('app.ui.scope', () => {
  const stored = ref(readStored())

  /** The window of the open batch, `{t0, t1}`, or null for the whole batch. */
  const active = computed(() => {
    const held = stored.value
    if (!held || held.batch !== useBatch().focusedId) return null
    return { t0: held.t0, t1: held.t1 }
  })

  /**
   * Narrow the open batch to a window. The samples selected outside it are
   * let go, so what the list hides is not what the sample ledger reads.
   *
   * @param {{t0: string, t1: string} | null} window
   */
  const setWindow = (window) => {
    const batch = useBatch().focusedId
    const next = normalizeWindow(window)
    if (!batch || !next) {
      clear()
      return
    }
    stored.value = { batch, ...next }
    const sample = useSample()
    const kept = sample.selected.filter((record) => inWindow(record, next))
    if (kept.length !== sample.selected.length) sample.selected = kept
  }

  /** Back to the whole batch. */
  const clear = () => {
    stored.value = null
  }

  /**
   * Take the window a location names, for the batch it names: what a shared
   * link, a reload and Back apply. A location without one is the whole batch.
   */
  const apply = (window, batch) => {
    const next = normalizeWindow(window)
    stored.value = next && batch ? { batch, ...next } : null
  }

  // Opening another batch leaves the window behind. A batch still to come (a
  // link applied, its chain converging) is no other batch.
  watch(
    () => useBatch().focusedId,
    (batch) => {
      if (batch && stored.value && stored.value.batch !== batch) stored.value = null
    }
  )

  watch(stored, (held) => {
    try {
      if (held) localStorage.setItem(SCOPE_KEY, JSON.stringify(held))
      else localStorage.removeItem(SCOPE_KEY)
    } catch {
      // Storage full or refused: the window still holds for this tab.
    }
  })

  // --- The seam to Explore --------------------------------------------------

  /**
   * The scope a range preset hands Explore: the open batch's instruments and
   * modes, and the preset's range. Explore reads it from here when it opens.
   */
  const handoff = ref(null)

  /**
   * Hand a range preset over to Explore with the batch's instruments and
   * modes. Does nothing while Explore is not a destination.
   *
   * @param {string} value - a preset of RANGE_PRESETS
   * @param {{instruments: string[], modes: string[]}} scope
   * @returns {boolean} whether it handed over
   */
  const toExplore = (value, { instruments = [], modes = [] } = {}) => {
    const preset = RANGE_PRESETS.find((p) => p.value === value)
    if (!preset || !exploreAvailable()) return false
    handoff.value = { v: 1, instruments, modes, polarity: null, range: { ...preset.range } }
    useDestination().go('explore')
    return true
  }

  return { active, setWindow, clear, apply, handoff, toExplore }
})
