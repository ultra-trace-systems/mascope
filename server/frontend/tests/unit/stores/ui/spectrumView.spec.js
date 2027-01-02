import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

import { SPECTRUM_VIEW_KEY, useSpectrumView } from '@/stores/ui/spectrumView'

vi.mock('@/lib/runtime', () => ({ runtime: { config: {} } }))
vi.mock('@/api', () => ({ api: { socket: { on: () => {} } } }))
vi.mock('@/api/client', () => ({ api: {} }))

// The sum spectrum's Peak / Pattern choice (MAS-2019) is kept in this browser
// and read back at the next page load.

let pinia = null
// A page load: a fresh pinia runs the store's setup, and its read of storage,
// again.
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useSpectrumView()
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  if (pinia) disposePinia(pinia)
  pinia = null
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('spectrum view store', () => {
  it('starts on the peak, also from a stored value it does not know', () => {
    expect(load().view).toBe('peak')
    localStorage.setItem(SPECTRUM_VIEW_KEY, 'everything')
    expect(load().view).toBe('peak')
  })

  it('keeps the choice through a page load', async () => {
    load().view = 'pattern'
    await nextTick()
    expect(load().view).toBe('pattern')
    load().view = 'peak'
    await nextTick()
    expect(load().view).toBe('peak')
  })

  it("is served as the app's ui.spectrumView", async () => {
    // A store among them asks the server something as it is set up
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
    const store = load()
    const { useUi } = await import('@/stores/ui')
    expect(useUi().spectrumView).toBe(store)
  })

  it('holds the choice for the session where storage is refused', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    const store = load()
    expect(store.view).toBe('peak')
    store.view = 'pattern'
    await nextTick()
    expect(store.view).toBe('pattern')
  })
})
