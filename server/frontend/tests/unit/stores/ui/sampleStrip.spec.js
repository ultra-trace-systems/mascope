import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

import { SAMPLE_STRIP_KEY, useSampleStrip } from '@/stores/ui/sampleStrip'

// The sample strip of the chemistry-first main area (MAS-713) is folded until
// opened, and open or folded is kept in this browser, read back at the next
// page load.

let pinia = null
// A page load: a fresh pinia runs the store's setup again, and its read of
// storage, while localStorage survives.
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useSampleStrip()
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  if (pinia) disposePinia(pinia)
  pinia = null
  vi.restoreAllMocks()
})

describe('sample strip store', () => {
  it('starts folded, with nothing stored', () => {
    expect(load().expanded).toBe(false)
  })

  it('keeps an open strip open through a page load, and a folded one folded', async () => {
    const strip = load()
    strip.expand()
    await nextTick()
    expect(JSON.parse(localStorage.getItem(SAMPLE_STRIP_KEY))).toEqual({ expanded: true })
    expect(load().expanded).toBe(true)

    const again = load()
    again.fold()
    await nextTick()
    expect(JSON.parse(localStorage.getItem(SAMPLE_STRIP_KEY))).toEqual({ expanded: false })
    expect(load().expanded).toBe(false)
  })

  it('toggles between the two', () => {
    const strip = load()
    strip.toggle()
    expect(strip.expanded).toBe(true)
    strip.toggle()
    expect(strip.expanded).toBe(false)
  })

  it('reads a stored value it does not know as folded', () => {
    for (const stored of ['nonsense', '{"expanded":"yes"}', '[true]', 'true']) {
      localStorage.setItem(SAMPLE_STRIP_KEY, stored)
      expect(load().expanded).toBe(false)
    }
  })

  it('holds the choice for the session where storage refuses it', async () => {
    const strip = load()
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    strip.expand()
    await nextTick()
    expect(strip.expanded).toBe(true)
  })
})
