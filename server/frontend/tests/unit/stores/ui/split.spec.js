import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

import { useSplit } from '@/stores/ui/split'

// The dashboard's splitter sizes, as each was last left, read back at a page
// load: the targeted layout's two, and the chemistry-first main area's ledger
// beside the detail (MAS-713).

let pinia = null
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useSplit()
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  if (pinia) disposePinia(pinia)
  pinia = null
})

describe('split store', () => {
  it('gives each splitter its default with nothing stored', () => {
    const split = load()
    expect([split.left, split.right]).toEqual([40, 60])
    expect([split.top, split.bottom]).toEqual([50, 50])
    expect([split.ledger, split.detail]).toEqual([42, 58])
  })

  it("reads the ledger and the detail back from the main area's own key", () => {
    localStorage.setItem('mascope-main-split', JSON.stringify([30, 70]))
    localStorage.setItem('mascope-dashboard-split', JSON.stringify([25, 75]))
    const split = load()
    expect([split.ledger, split.detail]).toEqual([30, 70])
    expect([split.left, split.right]).toEqual([25, 75])
  })
})
