import { describe, it, expect } from 'vitest'

import {
  MS2_FIELD,
  ms2GroupCount,
  ms2Marker,
  samplesWithMs2,
  samplesPanelLabel
} from '@/lib/panes/PaneBrowserSample/ms2.js'

const sample = (count) => ({ sample_item_id: `s-${count}`, [MS2_FIELD]: count })

describe('ms2GroupCount', () => {
  it('reads the listing field', () => {
    expect(ms2GroupCount(sample(3))).toBe(3)
  })

  it('reads none from a listing older than the inventory, or a bad value', () => {
    expect(ms2GroupCount({ sample_item_id: 's' })).toBe(0)
    expect(ms2GroupCount(sample(null))).toBe(0)
    expect(ms2GroupCount(sample(-1))).toBe(0)
    expect(ms2GroupCount(undefined)).toBe(0)
  })
})

describe('ms2Marker', () => {
  it('marks a sample that holds groups, with their count', () => {
    expect(ms2Marker(sample(1))).toEqual({ count: 1, tooltip: '1 MS2 group' })
    expect(ms2Marker(sample(4))).toEqual({ count: 4, tooltip: '4 MS2 groups' })
  })

  it('marks no sample that holds none', () => {
    expect(ms2Marker(sample(0))).toBeNull()
    expect(ms2Marker({})).toBeNull()
  })
})

describe('samplesWithMs2', () => {
  it('counts the samples that hold groups, not the groups', () => {
    expect(samplesWithMs2([sample(0), sample(5), sample(1), {}])).toBe(2)
    expect(samplesWithMs2([])).toBe(0)
    expect(samplesWithMs2(undefined)).toBe(0)
  })
})

describe('samplesPanelLabel', () => {
  it('reads as before for a batch without MS2', () => {
    expect(samplesPanelLabel([sample(0), sample(0)])).toBe('Samples (2)')
    expect(samplesPanelLabel([sample(0), sample(0)], 1)).toBe('Samples (1/2)')
  })

  it("says how many of the batch's samples hold MS2", () => {
    expect(samplesPanelLabel([sample(0), sample(2), sample(1)])).toBe('Samples (3, 2 with MS2)')
  })

  it('counts the whole batch while a search is typed', () => {
    expect(samplesPanelLabel([sample(0), sample(2), sample(1)], 0)).toBe(
      'Samples (0/3, 2 with MS2)'
    )
  })
})
