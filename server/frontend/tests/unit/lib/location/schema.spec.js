import { describe, it, expect } from 'vitest'
import {
  LOCATION_VERSION,
  emptyLocation,
  normalizeLocation,
  isEmptyLocation,
  locationsEqual,
  levelIds,
  LOCATION_LEVELS
} from '@/lib/location/schema'

const level = (field) => LOCATION_LEVELS.find((l) => l.field === field)

describe('location schema', () => {
  it('stamps the current version on an empty location', () => {
    expect(emptyLocation().v).toBe(LOCATION_VERSION)
    expect(isEmptyLocation(emptyLocation())).toBe(true)
  })

  it('normalizes ids and drops unknown / mistyped fields', () => {
    const loc = normalizeLocation({
      v: 999,
      workspace: 'w1',
      dataset: '',
      batch: 42,
      samples: ['s1', 's2', 7, null],
      ions: 'not-an-array',
      bogus: 'nope',
      tab: 'match'
    })

    expect(loc.v).toBe(LOCATION_VERSION) // version always restamped
    expect(loc.workspace).toBe('w1')
    expect(loc.dataset).toBe(null) // empty string -> null
    expect(loc.batch).toBe(null) // non-string -> null
    expect(loc.samples).toEqual(['s1', 's2']) // non-strings filtered out
    expect(loc.ions).toEqual([]) // non-array -> []
    expect(loc.tab).toBe('match')
    expect(loc).not.toHaveProperty('bogus')
  })

  it('rejects an invalid tab value', () => {
    expect(normalizeLocation({ tab: 'nonsense' }).tab).toBe(null)
    expect(normalizeLocation({ tab: 'sample' }).tab).toBe('sample')
  })

  // The sidebar's destination: Raw files or Recent in place of the batch.
  it("keeps the sidebar's destination, and drops one it does not know", () => {
    expect(normalizeLocation({ destination: 'raw-files' }).destination).toBe('raw-files')
    expect(normalizeLocation({ destination: 'recent' }).destination).toBe('recent')
    expect(normalizeLocation({ destination: 'nowhere' }).destination).toBe(null)
    expect(emptyLocation().destination).toBe(null)
    expect(isEmptyLocation({ destination: 'raw-files' })).toBe(false)
  })

  // The finder's filter goes with the finder, and nowhere else.
  it("keeps the finder's filter with the finder, in its normal form", () => {
    const filter = { v: 1, polarity: ['-', '+'], instrument: ['Orbi'] }
    const loc = normalizeLocation({ destination: 'find-samples', filter })

    expect(loc.destination).toBe('find-samples')
    expect(loc.filter).toEqual({ v: 1, instrument: ['orbi'], polarity: ['+', '-'] })
    expect(normalizeLocation({ destination: 'raw-files', filter }).filter).toBeNull()
    expect(normalizeLocation({ batch: 'b1', filter }).filter).toBeNull()
    expect(normalizeLocation({ destination: 'find-samples', filter: { v: 1 } }).filter).toBeNull()
    expect(normalizeLocation({ destination: 'find-samples', filter: 'x' }).filter).toBeNull()
    expect(emptyLocation().filter).toBeNull()
  })

  it("tells two places apart by the finder's filter", () => {
    const at = (polarity) => ({ destination: 'find-samples', filter: { v: 1, polarity } })
    expect(locationsEqual(at(['+']), at(['-']))).toBe(false)
    expect(locationsEqual(at(['+', '-']), at(['-', '+']))).toBe(true)
  })

  // Raw files was a chart tab: a location written then opens on Raw files
  // as a destination, and no tab.
  it('reads the old Raw files tab as the Raw files destination', () => {
    const loc = normalizeLocation({ tab: 'raw files' })
    expect(loc.tab).toBe(null)
    expect(loc.destination).toBe('raw-files')
    expect(normalizeLocation({ tab: 'raw files', destination: 'recent' }).destination).toBe(
      'recent'
    )
  })

  it("keeps the open batch peak's card, and reads none without it", () => {
    expect(normalizeLocation({ batch: 'b1', batchPeak: 'bp1' }).batchPeak).toBe('bp1')
    expect(normalizeLocation({ batch: 'b1', batchPeak: 7 }).batchPeak).toBe(null)
    expect(normalizeLocation({ batch: 'b1' }).batchPeak).toBe(null)
    expect(emptyLocation().batchPeak).toBe(null)
    expect(isEmptyLocation({ batchPeak: 'bp1' })).toBe(false)
  })

  it('treats a chain-only location as non-empty', () => {
    expect(isEmptyLocation({ workspace: 'w1' })).toBe(false)
    expect(isEmptyLocation({ ions: ['i1'] })).toBe(false)
    expect(isEmptyLocation({ tab: 'batch' })).toBe(false)
    expect(isEmptyLocation({ samples: [] })).toBe(true)
  })

  it('compares locations by value, ignoring key order and version', () => {
    expect(locationsEqual({ workspace: 'w1', v: 1 }, { v: 999, workspace: 'w1' })).toBe(true)
    expect(locationsEqual({ workspace: 'w1' }, { workspace: 'w2' })).toBe(false)
  })

  it('returns level ids as an array for single- and multi-select levels', () => {
    const loc = normalizeLocation({ batch: 'b1', samples: ['s1', 's2'] })
    expect(levelIds(loc, level('batch'))).toEqual(['b1'])
    expect(levelIds(loc, level('samples'))).toEqual(['s1', 's2'])
    expect(levelIds(loc, level('peak'))).toEqual([])
  })

  describe('the window', () => {
    const window = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }

    it('is none on an empty location', () => {
      expect(emptyLocation().window).toBeNull()
    })

    it('is kept with a batch, normalized, and dropped without one', () => {
      expect(normalizeLocation({ batch: 'b1', window }).window).toEqual(window)
      expect(
        normalizeLocation({
          batch: 'b1',
          window: { t0: '2026-01-01T10:00:00.000Z', t1: window.t1 }
        }).window
      ).toEqual(window)
      expect(normalizeLocation({ window }).window).toBeNull()
      expect(
        normalizeLocation({ batch: 'b1', window: { t0: window.t1, t1: window.t0 } }).window
      ).toBeNull()
    })

    it('counts as navigation, and in equality', () => {
      // A window always comes with its batch; the batch alone already counts.
      expect(isEmptyLocation({ batch: 'b1', window })).toBe(false)
      expect(locationsEqual({ batch: 'b1', window }, { batch: 'b1' })).toBe(false)
      expect(locationsEqual({ batch: 'b1', window }, { batch: 'b1', window: { ...window } })).toBe(
        true
      )
    })
  })
})
