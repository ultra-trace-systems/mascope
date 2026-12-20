import { describe, it, expect } from 'vitest'

import { axisTitle, sampleUnit, sharedUnit, unitOfSample, withUnit } from '@/lib/intensityUnits'

// The frontend labels intensities with the units the backend serves on each
// sample row and keeps no rule of its own: what it is not served, it does not
// name.

const ORBI = { sample_item_id: 'o', intensity_units: { intensity: 'counts', spectrum: 'counts' } }
const TOF = { sample_item_id: 't', intensity_units: { intensity: 'ions/s·ns', spectrum: 'ions/s' } }
const BARE = { sample_item_id: 'b' }

describe('sampleUnit', () => {
  it('reads the unit the sample row serves for the quantity', () => {
    expect(sampleUnit(ORBI, 'intensity')).toBe('counts')
    expect(sampleUnit(TOF, 'spectrum')).toBe('ions/s')
  })

  it('is null for a sample, or a quantity, served none', () => {
    expect(sampleUnit(BARE, 'intensity')).toBeNull()
    expect(sampleUnit(ORBI, 'area')).toBeNull()
    expect(sampleUnit({ intensity_units: { intensity: null } }, 'intensity')).toBeNull()
    expect(sampleUnit(null, 'intensity')).toBeNull()
  })
})

describe('unitOfSample', () => {
  it('finds the sample by its id', () => {
    expect(unitOfSample([ORBI, TOF], 't', 'intensity')).toBe('ions/s·ns')
  })

  it('is null for a sample not in the list, no id or no list', () => {
    expect(unitOfSample([ORBI], 'x', 'intensity')).toBeNull()
    expect(unitOfSample([ORBI], null, 'intensity')).toBeNull()
    expect(unitOfSample(undefined, 'o', 'intensity')).toBeNull()
  })
})

describe('sharedUnit', () => {
  it('is the unit every sample shares', () => {
    expect(sharedUnit([ORBI, { ...ORBI, sample_item_id: 'o2' }], 'intensity')).toBe('counts')
  })

  it('is null where the samples differ, or one is served none', () => {
    expect(sharedUnit([ORBI, TOF], 'intensity')).toBeNull()
    expect(sharedUnit([ORBI, BARE], 'intensity')).toBeNull()
  })

  it('is null for no samples', () => {
    expect(sharedUnit([], 'intensity')).toBeNull()
    expect(sharedUnit(undefined, 'intensity')).toBeNull()
  })
})

describe('withUnit and axisTitle', () => {
  it('put the unit after the text, or leave the text alone', () => {
    expect(withUnit('Peak intensity: 1.2e3', 'counts')).toBe('Peak intensity: 1.2e3 counts')
    expect(withUnit('Peak intensity: 1.2e3', null)).toBe('Peak intensity: 1.2e3')
    expect(axisTitle('Intensity', 'ions/s')).toBe('Intensity [ions/s]')
    expect(axisTitle('Intensity', '')).toBe('Intensity')
  })
})
