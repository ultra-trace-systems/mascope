import { describe, it, expect } from 'vitest'

import {
  BATCH_SEARCH_PPM,
  matchesLedgerSearch,
  parseLedgerSearch,
  runSearchWindow
} from '@/lib/ledger/search.js'

// The ledger's search box: a formula, a listed name or an m/z, the m/z within
// the scope's window.

const ROW = { texts: ['C6H12O6', 'Glucose', null], mzs: [181.0707, 182.0741] }
const matches = (query, window = BATCH_SEARCH_PPM) =>
  matchesLedgerSearch(parseLedgerSearch(query), ROW, window)

describe('parseLedgerSearch', () => {
  it('reads a number as an m/z, anything else as text, and blank as nothing', () => {
    expect(parseLedgerSearch(' 181.0707 ')).toMatchObject({ kind: 'mz', mz: 181.0707 })
    expect(parseLedgerSearch('181')).toMatchObject({ kind: 'mz', mz: 181 })
    expect(parseLedgerSearch('.5')).toMatchObject({ kind: 'mz', mz: 0.5 })
    expect(parseLedgerSearch('C6H12O6')).toEqual({ kind: 'text', text: 'c6h12o6' })
    // Not a number a reader types for an m/z.
    expect(parseLedgerSearch('1e3').kind).toBe('text')
    expect(parseLedgerSearch('0').kind).toBe('text')
    expect(parseLedgerSearch('   ')).toEqual({ kind: 'none' })
    expect(parseLedgerSearch(null)).toEqual({ kind: 'none' })
  })

  it('keeps the rounding of a typed m/z: half a unit in its last digit', () => {
    const halfWidth = (query) => parseLedgerSearch(query).halfWidth
    expect(halfWidth('181.07')).toBeCloseTo(0.005, 12)
    // Trailing zeros were typed, so they count.
    expect(halfWidth('181.0700')).toBeCloseTo(0.00005, 12)
    expect(halfWidth('181')).toBe(0.5)
    expect(halfWidth('181.')).toBe(0.5)
    expect(halfWidth('.5')).toBeCloseTo(0.05, 12)
  })
})

describe('matchesLedgerSearch', () => {
  it('matches a formula, ignoring case', () => {
    expect(matches('C6H12')).toBe(true)
    expect(matches('c6h12o6')).toBe(true)
    expect(matches('C7')).toBe(false)
  })

  it('matches a listed name', () => {
    expect(matches('gluc')).toBe(true)
    expect(matches('fructose')).toBe(false)
  })

  it('matches an m/z inside the window and not outside it', () => {
    // 181.0707 * 5e-6 = 0.000905
    expect(matches('181.0716')).toBe(true)
    expect(matches('181.0698')).toBe(true)
    expect(matches('181.0717')).toBe(false)
    expect(matches('181.0697')).toBe(false)
    // An isotope line's m/z finds the row it folds under.
    expect(matches('182.0741')).toBe(true)
    // An m/z is no text: the formula's digits do not match it.
    expect(matches('12')).toBe(false)
  })

  it("centres the window on the run's fitted centre", () => {
    // Measured 181.0707 for a query 2 ppm under it: off-centre by 2 ppm.
    const query = 181.0707 / (1 + 2e-6)
    const parsed = parseLedgerSearch(query.toFixed(6))
    expect(matchesLedgerSearch(parsed, ROW, { ppm: 0.5, centrePpm: 2 })).toBe(true)
    expect(matchesLedgerSearch(parsed, ROW, { ppm: 0.5, centrePpm: 0 })).toBe(false)
  })

  describe('an m/z typed with few decimals', () => {
    const RUN_GATE = { ppm: 1.9, centrePpm: 0 }
    const scopes = [
      ['a 1.9 ppm run gate', RUN_GATE],
      ["the batch's 5 ppm", BATCH_SEARCH_PPM]
    ]
    const finds = (query, mz, window) =>
      matchesLedgerSearch(parseLedgerSearch(query), { mzs: [mz] }, window)

    it.each(scopes)('finds every peak it rounds from, at %s', (_, window) => {
      // 181.0707 is 3.9 ppm from 181.07, outside the run's gate.
      expect(finds('181.07', 181.0707, window)).toBe(true)
      // 38.7 ppm away: beyond the rounding (27.6 ppm) and the window.
      expect(finds('181.07', 181.077, window)).toBe(false)
      expect(finds('181', 181.0707, window)).toBe(true)
      expect(finds('181', 182.0741, window)).toBe(false)
    })

    it('leaves the run gate to govern a query typed to full precision', () => {
      expect(finds('181.0707', 181.0707, RUN_GATE)).toBe(true)
      // 2.8 ppm away.
      expect(finds('181.0707', 181.0712, RUN_GATE)).toBe(false)
      // Its trailing zeros were typed: 181.0700 is no 181.07.
      expect(finds('181.0700', 181.0707, RUN_GATE)).toBe(false)
    })

    it("still shifts the window by the run's centre", () => {
      // 181.07 stands for 181.065 to 181.075; 181.0750 + 2.5 ppm is just outside
      // it at a centre of 0, inside at a centre of +2 ppm.
      const mz = 181.075 * (1 + 2.5e-6)
      expect(finds('181.07', mz, { ppm: 1, centrePpm: 0 })).toBe(false)
      expect(finds('181.07', mz, { ppm: 1, centrePpm: 2 })).toBe(true)
    })
  })

  it('matches every row on an empty query', () => {
    expect(matches('')).toBe(true)
    expect(matchesLedgerSearch(parseLedgerSearch(''), { texts: [], mzs: [] }, 5)).toBe(true)
  })
})

describe('runSearchWindow', () => {
  it("is the run's mass gate: its cap in fitted widths, about its fitted centre", () => {
    const run = {
      sigma_ppm: 0.8,
      mu_ppm: -1.2,
      config: { measurement_model: { gate: { cap_z: 2.5 } } }
    }
    expect(runSearchWindow(run)).toEqual({ ppm: 2, centrePpm: -1.2 })
  })

  it('caps at three widths where the run recorded no cap', () => {
    expect(runSearchWindow({ sigma_ppm: 1, mu_ppm: null })).toEqual({ ppm: 3, centrePpm: 0 })
  })

  it("searches at the batch's window for a run that states no width", () => {
    expect(runSearchWindow({ sigma_ppm: null })).toEqual({ ppm: BATCH_SEARCH_PPM, centrePpm: 0 })
    expect(runSearchWindow(null)).toEqual({ ppm: BATCH_SEARCH_PPM, centrePpm: 0 })
  })
})
