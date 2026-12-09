import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, it, expect, beforeEach } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import datatable from '@primevue/themes/aura/datatable'

import {
  useDensity,
  DENSITY_KEY,
  DEFAULT_DENSITY,
  DENSITY_OPTIONS,
  CELL_Y_REM,
  COMPACT_ROW_SAVING_PX
} from '@/stores/ui/density'

// Read as text: Vitest does not process CSS, so a `?raw` import is empty.
const css = readFileSync(
  join(import.meta.dirname, '..', '..', '..', '..', 'src', 'style.css'),
  'utf8'
)

const attribute = () => document.documentElement.dataset.density

describe('density store', () => {
  beforeEach(() => {
    // Pinia caches store instances and the localStorage shim is not cleared
    // between tests, so both are reset for the store's setup to run again;
    // the attribute is the page's and outlives a store.
    localStorage.clear()
    delete document.documentElement.dataset.density
    setActivePinia(createPinia())
  })

  it('offers comfortable and compact, comfortable first', () => {
    expect(DENSITY_OPTIONS.map(({ value }) => value)).toEqual(['comfortable', 'compact'])
    expect(useDensity().options).toEqual(DENSITY_OPTIONS)
  })

  describe('default', () => {
    it('is comfortable with nothing stored', () => {
      const store = useDensity()

      expect(DEFAULT_DENSITY).toBe('comfortable')
      expect(store.mode).toBe('comfortable')
      expect(store.compact).toBe(false)
    })

    it('is comfortable on an unknown stored value', () => {
      localStorage.setItem(DENSITY_KEY, 'cosy')

      expect(useDensity().mode).toBe('comfortable')
      expect(attribute()).toBe('comfortable')
    })
  })

  describe('persist', () => {
    it('restores the stored choice, so it survives a reload', () => {
      localStorage.setItem(DENSITY_KEY, 'compact')

      const store = useDensity()

      expect(store.mode).toBe('compact')
      expect(store.compact).toBe(true)
    })

    it('stores a change', async () => {
      const store = useDensity()

      store.mode = 'compact'
      await nextTick()
      expect(localStorage.getItem(DENSITY_KEY)).toBe('compact')

      store.mode = 'comfortable'
      await nextTick()
      expect(localStorage.getItem(DENSITY_KEY)).toBe('comfortable')
    })

    it('neither stores nor applies an unknown value, and falls back to the default', async () => {
      localStorage.setItem(DENSITY_KEY, 'compact')
      const store = useDensity()

      store.mode = 'cosy'
      await nextTick()
      await nextTick()

      expect(store.mode).toBe('comfortable')
      expect(localStorage.getItem(DENSITY_KEY)).toBe('comfortable')
      expect(attribute()).toBe('comfortable')
    })
  })

  describe('apply', () => {
    it('sets data-density on html as the store starts', () => {
      localStorage.setItem(DENSITY_KEY, 'compact')

      useDensity()

      expect(attribute()).toBe('compact')
    })

    it('sets comfortable on html with nothing stored', () => {
      useDensity()

      expect(attribute()).toBe('comfortable')
    })

    it('moves the attribute with a change', async () => {
      const store = useDensity()

      store.mode = 'compact'
      await nextTick()
      expect(attribute()).toBe('compact')

      store.mode = 'comfortable'
      await nextTick()
      expect(attribute()).toBe('comfortable')
    })
  })

  describe('rowHeight', () => {
    it('is the measured height in comfortable, whatever the size', () => {
      const store = useDensity()

      expect(store.rowHeight(35.74)).toBe(35.74)
      expect(store.rowHeight(49.69, 'default')).toBe(49.69)
    })

    it('takes off what compact takes off the cells of a small table', () => {
      localStorage.setItem(DENSITY_KEY, 'compact')
      const store = useDensity()

      // 2 x (0.375rem - 0.125rem) on the 13px base
      expect(store.rowHeight(35.74)).toBeCloseTo(35.74 - 6.5, 6)
      expect(store.rowHeight(35.74, 'small')).toBeCloseTo(29.24, 6)
    })

    it('takes off what compact takes off the cells of a default-size table', () => {
      localStorage.setItem(DENSITY_KEY, 'compact')
      const store = useDensity()

      // 2 x (0.75rem - 0.375rem) on the 13px base
      expect(store.rowHeight(49.69, 'default')).toBeCloseTo(49.69 - 9.75, 6)
    })

    it('follows a change of density', async () => {
      const store = useDensity()
      expect(store.rowHeight(28)).toBe(28)

      store.mode = 'compact'
      await nextTick()

      expect(store.rowHeight(28)).toBeCloseTo(21.5, 6)
    })

    it('refuses a size it has no saving for', () => {
      localStorage.setItem(DENSITY_KEY, 'compact')

      expect(() => useDensity().rowHeight(30, 'large')).toThrow(/unknown table size/)
    })
  })

  // The saving is arithmetic on paddings the store does not set: Aura's and
  // style.css's. Were either to move, a virtual scroller would slice its rows
  // at the wrong height and scrolling would drift, so both are read here.
  describe('the paddings the saving is made of', () => {
    const verticalRem = (padding) => parseFloat(padding.split(/\s+/)[0])

    it("match Aura's body cell padding for the default and small sizes", () => {
      expect(verticalRem(datatable.bodyCell.padding)).toBe(CELL_Y_REM.default)
      expect(verticalRem(datatable.bodyCell.sm.padding)).toBe(CELL_Y_REM.small)
    })

    it("match the small table's compact padding in style.css", () => {
      const rule = css.match(
        /:root\[data-density='compact'\] \.p-datatable-sm \{\s*--p-datatable-body-cell-sm-padding: ([^;]+);/
      )

      expect(rule).not.toBeNull()
      expect(verticalRem(rule[1])).toBe(CELL_Y_REM.compactSmall)
    })

    it('is taken on the 13px base style.css sets', () => {
      expect(css).toMatch(/html,\s*body \{[^}]*font-size: 13px;/)
      expect(COMPACT_ROW_SAVING_PX.small).toBeCloseTo(6.5, 6)
      expect(COMPACT_ROW_SAVING_PX.default).toBeCloseTo(9.75, 6)
    })

    it('takes a default-size table to the small size in compact', () => {
      const block = css.match(/:root\[data-density='compact'\] \{([^}]*)\}/)

      expect(block).not.toBeNull()
      expect(block[1]).toContain(
        '--p-datatable-body-cell-padding: var(--p-datatable-body-cell-sm-padding);'
      )
    })
  })
})
