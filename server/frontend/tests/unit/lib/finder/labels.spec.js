import { describe, it, expect } from 'vitest'

import {
  chemistryKey,
  filterChips,
  filterNames,
  instrumentKey,
  rangeLabel,
  sampleCount,
  valueLabel
} from '@/lib/finder/labels'

// What the finder calls a clause's values, in the facet column and on a chip.

const MODES = [
  { ionization_mode_name: 'Bromide', ionization_mechanism_ids: ['m2', 'm1'] },
  { ionization_mode_name: 'Bromide narrow', ionization_mechanism_ids: ['m1', 'm2', 'm2'] },
  { ionization_mode_name: 'Urea', ionization_mechanism_ids: ['m3'] },
  { ionization_mode_name: 'Empty', ionization_mechanism_ids: [] }
]

describe('the keys a filter is made of', () => {
  it('fold an instrument by its name, and a chemistry by its mechanisms', () => {
    expect(instrumentKey(' Orbi A ')).toBe('orbi a')
    expect(instrumentKey(null)).toBe('')
    expect(chemistryKey(['m2', 'm1', 'm2', null])).toBe('m1,m2')
    expect(chemistryKey(undefined)).toBe('')
  })
})

describe('filterNames', () => {
  it("names an instrument and a chemistry from the app's own lists", () => {
    const names = filterNames({ instruments: [{ instrument: 'Orbi A' }], modes: MODES })

    expect(names.instrument.get('orbi a')).toBe('Orbi A')
    // The modes of one chemistry share its key.
    expect(names.chemistry.get('m1,m2')).toBe('Bromide / Bromide narrow')
    expect(names.chemistry.get('m3')).toBe('Urea')
    expect(names.chemistry.get('')).toBe('Empty')
  })

  it("takes the facets' names over them, and keeps its own where a facet has none", () => {
    const names = filterNames({
      instruments: [{ instrument: 'ORBI A' }, { instrument: 'Orbi B' }],
      modes: MODES,
      facets: {
        instrument: [
          { value: 'orbi a', count: 3, label: 'Orbi A' },
          { value: 'orbi b', count: 1 }
        ],
        chemistry: [
          { value: 'm1,m2', count: 3, label: 'Bromide CIMS' },
          { value: 'm3', count: 1, label: null }
        ]
      }
    })

    expect(names.instrument.get('orbi a')).toBe('Orbi A')
    expect(names.instrument.get('orbi b')).toBe('Orbi B')
    expect(names.chemistry.get('m1,m2')).toBe('Bromide CIMS')
    expect(names.chemistry.get('m3')).toBe('Urea')
  })

  it('is empty with nothing to read from', () => {
    expect(filterNames()).toEqual({ instrument: new Map(), chemistry: new Map() })
  })
})

describe('valueLabel', () => {
  const names = filterNames({ instruments: [{ instrument: 'Orbi A' }], modes: MODES })

  it.each([
    ['instrument', 'orbi a', 'Orbi A'],
    ['instrument', 'gone', 'gone'],
    ['chemistry', 'm3', 'Urea'],
    ['chemistry', 'm9', 'Unknown chemistry'],
    ['chemistry', null, 'No chemistry'],
    ['polarity', '+', 'Positive'],
    ['polarity', '-', 'Negative'],
    ['polarity', null, 'No polarity'],
    ['instrument_type', 'orbi', 'Orbitrap'],
    ['instrument_type', 'tof', 'TOF'],
    ['instrument_type', null, 'Unknown type'],
    ['mz_range', [80, 750], '80 to 750'],
    ['mz_range', null, 'No m/z range'],
    ['method', 'a.meth', 'a.meth'],
    ['method', '', 'No method name'],
    ['ms2', true, 'With MS2'],
    ['ms2', false, 'Without MS2'],
    ['other', 5, '5']
  ])('calls %s %j "%s"', (clause, value, label) => {
    expect(valueLabel(clause, value, names)).toBe(label)
  })

  it('falls back to the key before the lists are there', () => {
    expect(valueLabel('instrument', 'orbi a')).toBe('orbi a')
    expect(valueLabel('chemistry', 'm3')).toBe('Unknown chemistry')
  })
})

describe('rangeLabel', () => {
  const label = (datetime_utc) => rangeLabel({ v: 1, datetime_utc })

  it('reads whole days as the first and the last day held', () => {
    expect(label({ from: '2026-01-05T00:00:00Z', to: '2026-01-08T00:00:00Z' })).toBe(
      '2026-01-05 to 2026-01-07'
    )
    expect(label({ from: '2026-01-05T00:00:00Z', to: '2026-01-06T00:00:00Z' })).toBe('2026-01-05')
    expect(label({ from: '2026-01-05T00:00:00Z' })).toBe('from 2026-01-05')
    expect(label({ to: '2026-01-08T00:00:00Z' })).toBe('until 2026-01-07')
  })

  it('reads any other as its instants', () => {
    expect(label({ from: '2026-01-05T06:30:00Z', to: '2026-01-08T00:00:00Z' })).toBe(
      '2026-01-05 06:30:00 to 2026-01-08 00:00:00 UTC'
    )
    expect(label({ from: '2026-01-05T06:30:00Z' })).toBe('from 2026-01-05 06:30:00 UTC')
    expect(label({ to: '2026-01-05T06:30:00Z' })).toBe('before 2026-01-05 06:30:00 UTC')
  })

  it('is none without the clause', () => {
    expect(rangeLabel({ v: 1 })).toBeNull()
  })
})

describe('filterChips', () => {
  const names = filterNames({ instruments: [{ instrument: 'Orbi A' }], modes: MODES })
  const words = (filter) => filterChips(filter, names).map((c) => `${c.label}: ${c.text}`)

  it("is one chip per value and one per whole clause, in the clauses' order", () => {
    const chips = filterChips(
      {
        v: 1,
        ms2: { has: true },
        polarity: ['+', null],
        mz_range: { rounded: [80, 750] },
        datetime_utc: { from: '2026-01-05T00:00:00Z' },
        instrument: ['orbi a']
      },
      names
    )

    expect(chips.map(({ id, clause, label, text }) => ({ id, clause, label, text }))).toEqual([
      { id: 'datetime_utc', clause: 'datetime_utc', label: 'Acquired', text: 'from 2026-01-05' },
      { id: 'instrument:orbi a', clause: 'instrument', label: 'Instrument', text: 'Orbi A' },
      { id: 'polarity:+', clause: 'polarity', label: 'Polarity', text: 'Positive' },
      { id: 'polarity:null', clause: 'polarity', label: 'Polarity', text: 'No polarity' },
      { id: 'mz_range', clause: 'mz_range', label: 'm/z range', text: '80 to 750' },
      { id: 'ms2', clause: 'ms2', label: 'MS2', text: 'With MS2' }
    ])
  })

  it('says the filter each leaves when it is taken out', () => {
    const filter = { v: 1, polarity: ['+', '-'], mz_range: { none: true } }
    const [plus, minus, mz] = filterChips(filter, names)

    expect(plus.without).toEqual({ v: 1, polarity: ['-'], mz_range: { none: true } })
    expect(minus.without).toEqual({ v: 1, polarity: ['+'], mz_range: { none: true } })
    expect(mz.without).toEqual({ v: 1, polarity: ['+', '-'] })
  })

  it('words the forms no facet lists, which a recipe or a link may carry', () => {
    expect(words({ v: 1, mz_range: { covers: [100, 200] } })).toEqual([
      'm/z range: covers 100 to 200'
    ])
    expect(words({ v: 1, mz_range: { overlaps: [100, 200] } })).toEqual([
      'm/z range: overlaps 100 to 200'
    ])
    expect(words({ v: 1, mz_range: { none: true } })).toEqual(['m/z range: No m/z range'])
    expect(words({ v: 1, ms2: { precursor: { mz: 250.1, tolerance: 0.02 } } })).toEqual([
      'MS2: precursor 250.1 ± 0.02'
    ])
    expect(
      words({
        v: 1,
        ms2: { precursor: { mz: 250.1, tolerance: 0.02, activation_kind: 'hcd', nce: [20, 40] } }
      })
    ).toEqual(['MS2: precursor 250.1 ± 0.02, hcd, NCE 20 to 40'])
  })

  it('has none for a filter that selects everything', () => {
    expect(filterChips({ v: 1 }, names)).toEqual([])
  })
})

describe('sampleCount', () => {
  it('counts in words', () => {
    expect(sampleCount(0)).toBe('0 samples')
    expect(sampleCount(1)).toBe('1 sample')
    expect(sampleCount(12040)).toBe('12,040 samples')
  })
})
