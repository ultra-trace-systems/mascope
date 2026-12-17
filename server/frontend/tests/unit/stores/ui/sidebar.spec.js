import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

import { RAIL_BELOW_PX, SIDEBAR_KEY, useSidebar } from '@/stores/ui/sidebar'

// The sidebar is open on a wide viewport and a rail on a narrow one, unless
// the person pins it either way; the pin is kept in this browser beside the
// splitters and read back at the next page load.

// A media query whose answer the test sets, and changes, by hand.
let media
const viewport = (width) => {
  const listeners = []
  media = {
    matches: width < RAIL_BELOW_PX,
    addEventListener: (type, listener) => listeners.push(listener),
    resize(next) {
      this.matches = next < RAIL_BELOW_PX
      for (const listener of listeners) listener({ matches: this.matches })
    }
  }
  vi.spyOn(window, 'matchMedia').mockImplementation(() => media)
}

let pinia = null
// A page load: a fresh pinia runs the store's setup again, and its read of
// storage, while localStorage survives.
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useSidebar()
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  if (pinia) disposePinia(pinia)
  pinia = null
  vi.restoreAllMocks()
})

describe('the sidebar by the viewport', () => {
  it('is open at 1920px and a rail at 1280px', () => {
    viewport(1920)
    expect(load().mode).toBe('open')

    viewport(1280)
    const sidebar = load()
    expect(sidebar.mode).toBe('rail')
    expect(sidebar.rail).toBe(true)
  })

  it('folds and opens again as the window is resized', async () => {
    viewport(1920)
    const sidebar = load()

    media.resize(1280)
    await nextTick()
    expect(sidebar.rail).toBe(true)

    media.resize(1500)
    await nextTick()
    expect(sidebar.rail).toBe(false)
  })
})

describe('the pin', () => {
  it('folds the sidebar at any width, and is read back at the next load', async () => {
    viewport(1920)
    const sidebar = load()

    sidebar.toggle()
    await nextTick()

    expect(sidebar.mode).toBe('rail')
    expect(JSON.parse(localStorage.getItem(SIDEBAR_KEY))).toEqual({ pinned: 'rail' })
    expect(load().mode).toBe('rail')
  })

  it('opens the rail at a narrow width, and is read back at the next load', async () => {
    viewport(1280)
    const sidebar = load()

    sidebar.setMode('open')
    await nextTick()

    expect(sidebar.mode).toBe('open')
    const reloaded = load()
    expect(reloaded.mode).toBe('open')
    // A pin holds whatever the width does.
    media.resize(1000)
    await nextTick()
    expect(reloaded.mode).toBe('open')
  })

  // A pin that says what the width would give anyway is no pin: from there the
  // sidebar follows the width again.
  it('is dropped when it matches what the width gives', async () => {
    viewport(1920)
    const sidebar = load()
    sidebar.toggle()
    await nextTick()

    sidebar.toggle()
    await nextTick()

    expect(sidebar.pinned).toBeNull()
    expect(localStorage.getItem(SIDEBAR_KEY)).toBeNull()
    media.resize(1280)
    await nextTick()
    expect(sidebar.rail).toBe(true)
  })

  it('ignores a stored value that is not a pin', () => {
    viewport(1920)
    localStorage.setItem(SIDEBAR_KEY, '{"pinned":"sideways"}')
    expect(load().mode).toBe('open')
    localStorage.setItem(SIDEBAR_KEY, 'not json')
    expect(load().mode).toBe('open')
  })
})

describe('the flyout', () => {
  it('opens over the main area only from the rail', () => {
    viewport(1920)
    const open = load()
    open.openFlyout()
    expect(open.flyout).toBe(false)

    viewport(1280)
    const rail = load()
    rail.openFlyout()
    expect(rail.flyout).toBe(true)
    rail.closeFlyout()
    expect(rail.flyout).toBe(false)
  })

  it('closes when the sidebar is pinned open, and is never kept', async () => {
    viewport(1280)
    const sidebar = load()
    sidebar.openFlyout()

    sidebar.setMode('open')
    await nextTick()

    expect(sidebar.flyout).toBe(false)
    expect(localStorage.getItem(SIDEBAR_KEY)).toBe('{"pinned":"open"}')
  })

  it('closes when the window grows past the rail', async () => {
    viewport(1280)
    const sidebar = load()
    sidebar.openFlyout()

    media.resize(1920)
    await nextTick()

    expect(sidebar.flyout).toBe(false)
  })
})
