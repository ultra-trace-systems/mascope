import { describe, it, expect } from 'vitest'

import {
  dayRange,
  emptyFilter,
  filterParam,
  filtersEqual,
  hasValue,
  isEmptyFilter,
  mergeFacet,
  monthBars,
  normalizeFilter,
  parseFilterParam,
  rangeEnds,
  toggleValue,
  withClause
} from '@/lib/finder/filter'

// The sample filter's grammar, as the server reads it (filter_schema.py;
// docs/dev/sample_filters_and_metadata.md, section 4.1).

const DAY = 24 * 60 * 60 * 1000
const at = (iso) => Date.parse(iso)

describe('normalizeFilter', () => {
  it("keeps every clause that reads, in the server's order", () => {
    const filter = normalizeFilter({
      ms2: { has: true },
      method: ['a.meth'],
      instrument_type: ['tof'],
      mz_range: { rounded: [80, 750] },
      polarity: ['+'],
      chemistry: ['m1,m2'],
      instrument: ['orbi'],
      datetime_utc: { from: '2026-01-01T00:00:00Z', to: '2026-02-01T00:00:00Z' },
      v: 1
    })

    expect(JSON.stringify(filter)).toBe(
      JSON.stringify({
        v: 1,
        datetime_utc: { from: '2026-01-01T00:00:00Z', to: '2026-02-01T00:00:00Z' },
        instrument: ['orbi'],
        chemistry: ['m1,m2'],
        polarity: ['+'],
        mz_range: { rounded: [80, 750] },
        instrument_type: ['tof'],
        method: ['a.meth'],
        ms2: { has: true }
      })
    )
  })

  it.each([null, undefined, 'x', [], {}, { instrument: ['orbi'] }, { v: 2, instrument: ['orbi'] }])(
    'reads %j as no filter',
    (raw) => {
      expect(normalizeFilter(raw)).toEqual({ v: 1 })
    }
  )

  it('leaves out a clause it does not know, and one that does not read', () => {
    expect(
      normalizeFilter({
        v: 1,
        status: ['failed'],
        instrument: 'orbi',
        polarity: ['x'],
        instrument_type: ['quad'],
        method: [],
        mz_range: [80, 750],
        datetime_utc: '2026',
        ms2: true
      })
    ).toEqual({ v: 1 })
  })

  it('folds names, and lists each value once and sorted, a null last', () => {
    const filter = normalizeFilter({
      v: 1,
      instrument: [' Orbi B ', 'orbi a', 'ORBI B', ' '],
      method: ['B.meth', null, ' a.meth', ''],
      polarity: [null, '-', '+'],
      chemistry: [null, 'm2', '']
    })

    expect(filter.instrument).toEqual(['orbi a', 'orbi b'])
    expect(filter.method).toEqual(['', 'a.meth', 'b.meth'])
    expect(filter.polarity).toEqual(['+', '-', null])
    // A mode with no mechanisms has the empty key, one sample none at all.
    expect(filter.chemistry).toEqual(['', 'm2', null])
  })

  describe('the time', () => {
    const time = (datetime_utc) => normalizeFilter({ v: 1, datetime_utc }).datetime_utc

    it('writes an instant in UTC, and reads one with no offset as UTC', () => {
      expect(time({ from: '2026-01-01T02:00:00+02:00' })).toEqual({ from: '2026-01-01T00:00:00Z' })
      expect(time({ to: '2026-01-01T02:00:00' })).toEqual({ to: '2026-01-01T02:00:00Z' })
      expect(time({ to: '2026-01-01' })).toEqual({ to: '2026-01-01T00:00:00Z' })
      expect(time({ to: '2026-01-01T02:00:00.25Z' })).toEqual({ to: '2026-01-01T02:00:00.250Z' })
    })

    it('drops a range that is empty, backwards or unreadable', () => {
      expect(time({})).toBeUndefined()
      expect(time({ from: 'soon' })).toBeUndefined()
      expect(time({ from: 5 })).toBeUndefined()
      expect(time({ from: '2026-01-02T00:00:00Z', to: '2026-01-01T00:00:00Z' })).toBeUndefined()
      expect(time({ from: '2026-01-01T00:00:00Z', to: '2026-01-01T00:00:00Z' })).toBeUndefined()
    })
  })

  describe('the m/z range', () => {
    const mz = (mz_range) => normalizeFilter({ v: 1, mz_range }).mz_range

    it('holds one form', () => {
      expect(mz({ covers: [100, 200] })).toEqual({ covers: [100, 200] })
      expect(mz({ overlaps: [100.5, 200] })).toEqual({ overlaps: [100.5, 200] })
      expect(mz({ rounded: [80, 750] })).toEqual({ rounded: [80, 750] })
      expect(mz({ none: true })).toEqual({ none: true })
    })

    it('drops one the server would refuse', () => {
      expect(mz({ rounded: [82, 750] })).toBeUndefined()
      expect(mz({ covers: [200, 100] })).toBeUndefined()
      expect(mz({ covers: [-1, 100] })).toBeUndefined()
      expect(mz({ covers: [100] })).toBeUndefined()
      expect(mz({ covers: ['100', '200'] })).toBeUndefined()
      expect(mz({ none: false })).toBeUndefined()
    })
  })

  describe('MS2', () => {
    const ms2 = (raw) => normalizeFilter({ v: 1, ms2: raw }).ms2

    it('holds whether there is any, or a precursor', () => {
      expect(ms2({ has: false })).toEqual({ has: false })
      const precursor = { mz: 250.1, tolerance: 0.02, activation_kind: 'hcd', nce: [20, 40] }
      expect(ms2({ precursor })).toEqual({ precursor })
      expect(ms2({ precursor: { mz: 250.1, tolerance: 0 } })).toEqual({
        precursor: { mz: 250.1, tolerance: 0 }
      })
      // A half of it that does not read is left out, not the precursor.
      expect(
        ms2({ precursor: { mz: 250.1, tolerance: 0, activation_kind: 3, nce: [40] } })
      ).toEqual({ precursor: { mz: 250.1, tolerance: 0 } })
    })

    it('drops one that is neither', () => {
      expect(ms2({})).toBeUndefined()
      expect(ms2({ precursor: { mz: 0, tolerance: 1 } })).toBeUndefined()
      expect(ms2({ precursor: { mz: 100, tolerance: -1 } })).toBeUndefined()
      expect(ms2({ precursor: { mz: 100 } })).toBeUndefined()
    })
  })
})

describe('filters as values', () => {
  it('are empty with no clause that reads', () => {
    expect(isEmptyFilter(emptyFilter())).toBe(true)
    expect(isEmptyFilter(null)).toBe(true)
    expect(isEmptyFilter({ v: 1, instrument: [] })).toBe(true)
    expect(isEmptyFilter({ v: 1, polarity: ['+'] })).toBe(false)
  })

  it('are equal whatever order or spelling they are in', () => {
    expect(
      filtersEqual(
        { v: 1, polarity: ['-', '+'], instrument: ['Orbi'] },
        { instrument: ['orbi'], polarity: ['+', '-'], v: 1 }
      )
    ).toBe(true)
    expect(filtersEqual({ v: 1, polarity: ['+'] }, { v: 1, polarity: ['-'] })).toBe(false)
  })

  it('take one clause in place of another, or none', () => {
    const filter = { v: 1, polarity: ['+'], instrument: ['orbi'] }
    expect(withClause(filter, 'polarity', ['-'])).toEqual({
      v: 1,
      instrument: ['orbi'],
      polarity: ['-']
    })
    expect(withClause(filter, 'polarity', null)).toEqual({ v: 1, instrument: ['orbi'] })
    expect(withClause(undefined, 'polarity', ['-'])).toEqual({ v: 1, polarity: ['-'] })
  })
})

describe('toggleValue', () => {
  it('adds to a list and takes out of it, and drops the clause with its last value', () => {
    let filter = toggleValue(emptyFilter(), 'polarity', '-')
    expect(filter).toEqual({ v: 1, polarity: ['-'] })
    filter = toggleValue(filter, 'polarity', null)
    expect(filter).toEqual({ v: 1, polarity: ['-', null] })
    filter = toggleValue(filter, 'polarity', '-')
    expect(filter).toEqual({ v: 1, polarity: [null] })
    expect(toggleValue(filter, 'polarity', null)).toEqual({ v: 1 })
  })

  it('takes one m/z range in place of another, and off again', () => {
    let filter = toggleValue(emptyFilter(), 'mz_range', [80, 750])
    expect(filter).toEqual({ v: 1, mz_range: { rounded: [80, 750] } })
    filter = toggleValue(filter, 'mz_range', [120, 750])
    expect(filter).toEqual({ v: 1, mz_range: { rounded: [120, 750] } })
    filter = toggleValue(filter, 'mz_range', null)
    expect(filter).toEqual({ v: 1, mz_range: { none: true } })
    expect(toggleValue(filter, 'mz_range', null)).toEqual({ v: 1 })
  })

  it('takes with MS2 in place of without', () => {
    const filter = toggleValue(emptyFilter(), 'ms2', false)
    expect(filter).toEqual({ v: 1, ms2: { has: false } })
    expect(toggleValue(filter, 'ms2', true)).toEqual({ v: 1, ms2: { has: true } })
    expect(toggleValue(filter, 'ms2', false)).toEqual({ v: 1 })
  })
})

describe('mergeFacet', () => {
  const BUCKETS = [
    { value: 'orbi', count: 40, label: 'Orbi' },
    { value: 'tof', count: 2, label: 'TOF' }
  ]

  it('says which of the values the filter selects, in the order they came', () => {
    expect(mergeFacet({ v: 1, instrument: ['tof'] }, 'instrument', BUCKETS)).toEqual([
      { value: 'orbi', count: 40, label: 'Orbi', on: false },
      { value: 'tof', count: 2, label: 'TOF', on: true }
    ])
  })

  it('keeps a selected value no sample has, with a count of 0', () => {
    expect(mergeFacet({ v: 1, instrument: ['gone', 'tof'] }, 'instrument', BUCKETS)).toEqual([
      { value: 'orbi', count: 40, label: 'Orbi', on: false },
      { value: 'tof', count: 2, label: 'TOF', on: true },
      { value: 'gone', count: 0, on: true }
    ])
  })

  it('reads the clauses that hold one form', () => {
    const ranges = [{ value: [80, 750], count: 3 }]
    const merged = (mz_range) => mergeFacet({ v: 1, mz_range }, 'mz_range', ranges)

    expect(merged({ rounded: [80, 750] })).toEqual([{ value: [80, 750], count: 3, on: true }])
    expect(merged({ rounded: [90, 100] }).at(-1)).toEqual({ value: [90, 100], count: 0, on: true })
    expect(merged({ none: true }).at(-1)).toEqual({ value: null, count: 0, on: true })
    // No value of the list stands for these.
    expect(merged({ covers: [100, 200] })).toEqual([{ value: [80, 750], count: 3, on: false }])
    expect(mergeFacet({ v: 1, ms2: { has: true } }, 'ms2', [{ value: false, count: 9 }])).toEqual([
      { value: false, count: 9, on: false },
      { value: true, count: 0, on: true }
    ])
    const precursor = { precursor: { mz: 100, tolerance: 1 } }
    expect(mergeFacet({ v: 1, ms2: precursor }, 'ms2', [])).toEqual([])
  })

  it('is the chosen values alone before the counts are there', () => {
    expect(mergeFacet({ v: 1, polarity: ['+'] }, 'polarity', undefined)).toEqual([
      { value: '+', count: 0, on: true }
    ])
    expect(mergeFacet(emptyFilter(), 'polarity', null)).toEqual([])
    expect(hasValue(emptyFilter(), 'polarity', '+')).toBe(false)
  })
})

describe('the days of a range', () => {
  it('are whole ones in UTC, from the first to the end of the last', () => {
    expect(dayRange(at('2026-01-05T13:00:00Z'), at('2026-01-07T02:00:00Z'))).toEqual({
      from: '2026-01-05T00:00:00Z',
      to: '2026-01-08T00:00:00Z'
    })
    // Ends on a day's edge stay there.
    expect(dayRange(at('2026-01-05T00:00:00Z'), at('2026-01-07T00:00:00Z'))).toEqual({
      from: '2026-01-05T00:00:00Z',
      to: '2026-01-07T00:00:00Z'
    })
  })

  it('hold one day at least', () => {
    const noon = at('2026-01-05T12:00:00Z')
    expect(dayRange(noon, noon)).toEqual({
      from: '2026-01-05T00:00:00Z',
      to: '2026-01-06T00:00:00Z'
    })
    const midnight = at('2026-01-05T00:00:00Z')
    expect(dayRange(midnight, midnight)).toEqual({
      from: '2026-01-05T00:00:00Z',
      to: '2026-01-06T00:00:00Z'
    })
  })

  it('may be open at either end, and are none open at both', () => {
    const noon = at('2026-01-05T12:00:00Z')
    expect(dayRange(noon, null)).toEqual({ from: '2026-01-05T00:00:00Z' })
    expect(dayRange(null, noon)).toEqual({ to: '2026-01-06T00:00:00Z' })
    expect(dayRange(null, null)).toBeNull()
  })

  it('read back as instants', () => {
    const from = at('2026-01-05T00:00:00Z')
    expect(rangeEnds({ v: 1, datetime_utc: { from: '2026-01-05T00:00:00Z' } })).toEqual({
      from,
      to: null
    })
    expect(rangeEnds({ v: 1, datetime_utc: dayRange(from, from + 2 * DAY) })).toEqual({
      from,
      to: from + 2 * DAY
    })
    expect(rangeEnds(emptyFilter())).toEqual({ from: null, to: null })
  })
})

describe('monthBars', () => {
  it('is a bar over each month counted', () => {
    expect(
      monthBars([
        { value: '2025-12', count: 4 },
        { value: '2026-02', count: 1 }
      ])
    ).toEqual([
      { id: '2025-12', start: Date.UTC(2025, 11), end: Date.UTC(2026, 0), count: 4 },
      { id: '2026-02', start: Date.UTC(2026, 1), end: Date.UTC(2026, 2), count: 1 }
    ])
    expect(monthBars(undefined)).toEqual([])
  })
})

describe('the filter in an address', () => {
  it('goes there and back', () => {
    const filter = { v: 1, instrument: ['orbi'], polarity: ['+', null] }
    expect(filterParam(filter)).toBe('{"v":1,"instrument":["orbi"],"polarity":["+",null]}')
    expect(parseFilterParam(filterParam(filter))).toEqual(filter)
  })

  it('is none for a filter that selects everything, and for one that does not read', () => {
    expect(filterParam(emptyFilter())).toBeNull()
    expect(parseFilterParam(null)).toBeNull()
    expect(parseFilterParam('')).toBeNull()
    expect(parseFilterParam('{"v":1')).toBeNull()
    expect(parseFilterParam('{"v":1}')).toBeNull()
    expect(parseFilterParam('{"v":1,"instrument":"orbi"}')).toBeNull()
  })
})
