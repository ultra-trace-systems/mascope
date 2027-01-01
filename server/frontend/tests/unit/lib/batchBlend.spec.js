import { describe, expect, it } from 'vitest'

import { blendOf, blendSummary, blendTooltip } from '@/lib/batchBlend'
import { batchPeakLabel } from '@/lib/batchChart'

const record = (extra = {}) => ({
  formulas: ['C7H14O5', 'C6H12NO'],
  ions: ['C7H13O5-', 'C6H12NO4-'],
  n: [488, 20],
  axis: 'time',
  intensity: { p: 0.2, separation: 0.6, separates: false, brighter: 'C7H14O5' },
  time: { p: 4.3e-71, runs: 2, expected_runs: 39.43, separates: true, earlier: 'C6H12NO' },
  ...extra
})

describe('batchBlend', () => {
  it('reads the reason off a batch peak, null where none stands', () => {
    expect(blendOf({ blend: record() })).toEqual(record())
    expect(blendOf({ blend: null })).toBeNull()
    expect(blendOf({})).toBeNull()
    expect(blendOf(null)).toBeNull()
    expect(blendOf({ blend: { formulas: ['C7H14O5'] } })).toBeNull()
  })

  it('names the two formulas and the axis that parts them', () => {
    expect(blendSummary(record())).toBe(
      'Probable blend of C7H14O5 and C6H12NO, separated by acquisition time'
    )
    expect(blendSummary(record({ axis: 'intensity' }))).toBe(
      'Probable blend of C7H14O5 and C6H12NO, separated by intensity'
    )
    expect(blendSummary(null)).toBe('')
  })

  it('says which formula holds the early samples, and how few runs they come in', () => {
    const text = blendTooltip(record())
    expect(text).toContain(
      'C7H14O5 (C7H13O5-) in 488 samples and C6H12NO (C6H12NO4-) in 20 samples'
    )
    expect(text).toContain('C6H12NO is in the early samples and C7H14O5 in the late ones')
    expect(text).toContain(
      '2 blocks in acquisition order, where a random order would give about 39'
    )
    expect(text).toContain('p < 0.001')
    // An axis that does not part them is not described.
    expect(text).not.toContain('brighter samples')
    expect(text).toContain('The consensus and its tier are unchanged')
  })

  it('says the formulas come in blocks, not early and late, past a single switch', () => {
    // A block of one formula in the middle of the batch: the other on both
    // sides, though its mean rank is the earlier.
    const text = blendTooltip(
      record({
        time: { p: 0.000582, runs: 3, expected_runs: 6.83, separates: true, earlier: 'C6H12NO' }
      })
    )
    expect(text).toContain(
      'C7H14O5 and C6H12NO come in blocks: 3 blocks in acquisition order, ' +
        'where a random order would give about 7 (p < 0.001).'
    )
    expect(text).not.toContain('early samples')
    expect(text).not.toContain('late ones')
  })

  it('says which formula holds the bright samples, and how cleanly', () => {
    const text = blendTooltip(
      record({
        axis: 'intensity',
        intensity: { p: 0.0034, separation: 0.07, separates: true, brighter: 'C6H12NO' },
        time: null
      })
    )
    expect(text).toContain('C6H12NO is in the brighter samples and C7H14O5 in the dimmer ones')
    expect(text).toContain(
      'in 93% of the pairs of one sample of each, the C6H12NO sample is the brighter (p = 0.0034)'
    )
    expect(text).not.toContain('blocks in acquisition order')
  })

  it('describes both axes where both part them', () => {
    const text = blendTooltip(
      record({ intensity: { p: 1e-9, separation: 0.98, separates: true, brighter: 'C7H14O5' } })
    )
    expect(text).toContain('is in the brighter samples')
    expect(text).toContain('is in the early samples')
  })

  it('writes a record from a server without ions or counts plainly', () => {
    const text = blendTooltip(record({ ions: undefined, n: undefined }))
    expect(text).toContain('It is assigned C7H14O5 and C6H12NO.')
    expect(blendTooltip(null)).toBe('')
  })
})

describe('batchPeakLabel', () => {
  it('names a blended batch peak by both its formulas, the consensus first', () => {
    expect(batchPeakLabel({ consensus_formula: 'C7H14O5', mz: 177.077, blend: record() })).toBe(
      'C7H14O5 + C6H12NO'
    )
  })

  it('names any other batch peak by its formula, or its m/z', () => {
    expect(batchPeakLabel({ consensus_formula: 'C7H14O5', mz: 177.077, blend: null })).toBe(
      'C7H14O5'
    )
    expect(batchPeakLabel({ consensus_formula: null, mz: 177.07706 })).toBe('m/z 177.0771')
  })

  it('names a reagent or artifact anchor by its ion, as the ledger does', () => {
    const anchor = { consensus_formula: null, mz: 78.9183, consensus_ion_formula: 'Br-' }
    expect(batchPeakLabel({ ...anchor, consensus_role: 'reagent' })).toBe('Br-')
    expect(batchPeakLabel({ ...anchor, consensus_role: 'artifact' })).toBe('Br-')
    // The ion names the peak only where a role accounts for it.
    expect(batchPeakLabel({ ...anchor, consensus_role: null })).toBe('m/z 78.9183')
    // A consensus formula still comes first.
    expect(
      batchPeakLabel({ ...anchor, consensus_formula: 'CH3Br', consensus_role: 'reagent' })
    ).toBe('CH3Br')
  })
})
