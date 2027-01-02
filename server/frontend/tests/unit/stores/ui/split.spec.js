import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

import { useSplit, defaultSplit, LEFT_COLUMN } from '@/stores/ui/split'

// The dashboard's splitter sizes: a default that follows the splitter's width
// (MAS-158) until the person moves the divider, then the sizes it was left at,
// read back at a page load.

let pinia = null
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useSplit()
}
const stored = (key) => JSON.parse(localStorage.getItem(key))

beforeEach(() => localStorage.clear())
afterEach(() => {
  vi.restoreAllMocks()
  if (pinia) disposePinia(pinia)
  pinia = null
})

describe('defaultSplit', () => {
  /** The left column's default width in pixels. */
  const left = (width, rule) => Math.round((defaultSplit(width, rule)[0] * width) / 100)

  // The splitter's width in a window of 1280, 1920 and 2560 pixels, as
  // measured with the sidebar as it comes (a rail at 1280) and the strip folded.
  it.each([
    [1171, 520],
    [1627, 683],
    [2267, 952],
    [3547, 1110]
  ])('gives the ledger, in %i px, %i px', (width, px) => {
    expect(left(width)).toBe(px)
  })

  it.each([
    [1000, 420],
    [1209, 496],
    [1665, 670],
    [2305, 670]
  ])('gives the sample table, in %i px, %i px', (width, px) => {
    expect(left(width, LEFT_COLUMN.columns)).toBe(px)
  })

  it('never gives the left column over half, as beside an open sample table', () => {
    expect(defaultSplit(700)).toEqual([50, 50])
  })

  it('shares out the whole width', () => {
    const [a, b] = defaultSplit(1171)
    expect(a + b).toBeCloseTo(100)
  })
})

describe('split store', () => {
  it('gives each splitter its share with nothing stored and no width yet', () => {
    const split = load()
    expect(split.columns).toEqual([41, 59])
    expect(split.rows).toEqual([50, 50])
    expect(split.main).toEqual([42, 58])
  })

  it.each(['main', 'columns'])('follows the width of %s while the divider is unmoved', (name) => {
    const split = load()
    split.fit(name, 1171)
    expect(split[name]).toEqual(defaultSplit(1171, LEFT_COLUMN[name]))
    split.fit(name, 2267)
    expect(split[name]).toEqual(defaultSplit(2267, LEFT_COLUMN[name]))
    expect(localStorage).toHaveLength(0)
  })

  it('keeps its sizes while the splitter is hidden', () => {
    const split = load()
    split.fit('main', 1171)
    split.fit('main', 0)
    expect(split.main).toEqual(defaultSplit(1171))
  })

  it('lets a stored value win over the width, each splitter from its own key', () => {
    localStorage.setItem('mascope-main-split', '[30,70]')
    localStorage.setItem('mascope-dashboard-split', '[25,75]')
    localStorage.setItem('mascope-browser-split', '[20,80]')
    const split = load()
    split.fit('main', 1171)
    split.fit('columns', 1171)
    expect(split.main).toEqual([30, 70])
    expect(split.columns).toEqual([25, 75])
    expect(split.rows).toEqual([20, 80])
  })

  it.each(['not json', '[30]', '["a","b"]', '{"0":30}'])('reads %s as nothing stored', (value) => {
    localStorage.setItem('mascope-main-split', value)
    const split = load()
    split.fit('main', 1171)
    expect(split.main).toEqual(defaultSplit(1171))
  })

  it('keeps the sizes a divider was left at, through a resize and a reload', () => {
    const split = load()
    split.fit('main', 1171)
    split.keep('main', [35, 65])
    split.fit('main', 2267)
    expect(split.main).toEqual([35, 65])
    expect(stored('mascope-main-split')).toEqual([35, 65])
    expect(load().main).toEqual([35, 65])
  })

  it('does not take the default let go of where it was for a move', () => {
    const split = load()
    split.fit('main', 1171)
    split.keep('main', [...split.main])
    expect(localStorage).toHaveLength(0)
    split.fit('main', 2267)
    expect(split.main).toEqual(defaultSplit(2267))
  })

  it("keeps a copy, not PrimeVue's array, which the next drag writes to", () => {
    const split = load()
    const sizes = [35, 65]
    split.keep('main', sizes)
    sizes[0] = 40
    expect(split.main[0]).toBe(35)
  })

  it('holds the sizes for the session where storage is refused', () => {
    const split = load()
    const refuse = vi.spyOn(localStorage, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    split.keep('main', [35, 65])
    expect(refuse).toHaveBeenCalledOnce()
    split.fit('main', 1171)
    expect(split.main).toEqual([35, 65])
  })
})
