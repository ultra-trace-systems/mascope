import { describe, it, expect } from 'vitest'

import { OPEN_MATCH_WHY, batchPeakIonIn, openMatchEntry } from '@/lib/ledger/openMatch.js'
import { matchCollectionOf } from '@/lib/matchCollections'

// Open match on a target row of the ledger (MAS-713, decided in MAS-1772):
// which ion a batch peak names in the focused sample, and what the entry
// offers. The store around it is openMatchStore.spec.js.

describe('matchCollectionOf, the peak browser rule', () => {
  it('takes the focused collection where it holds the ion', () => {
    expect(matchCollectionOf(['tc-1', 'tc-2', 'tc-3'], 'tc-2')).toBe('tc-2')
  })

  it('takes the first that holds it where the focused one does not', () => {
    expect(matchCollectionOf(['tc-1', 'tc-2'], 'tc-9')).toBe('tc-1')
    expect(matchCollectionOf(['tc-1', 'tc-2'], null)).toBe('tc-1')
  })

  it('has none where no collection holds it', () => {
    expect(matchCollectionOf([], 'tc-1')).toBeNull()
    expect(matchCollectionOf(null, 'tc-1')).toBeNull()
  })
})

describe('batchPeakIonIn', () => {
  const ROW = {
    consensus_formula: 'C7H8',
    consensus_ion_formula: 'C7H9+',
    ionization_mechanism_id: 'mech-h'
  }
  const row = (fields) => ({
    target_ion_id: 'ti-1',
    assigned_formula: 'C7H8',
    ion_formula: 'C7H9+',
    ionization_mechanism_id: 'mech-h',
    ...fields
  })

  it("reads the ion off the sample's row of the consensus formula", () => {
    const rows = [row({ target_ion_id: 'ti-9', assigned_formula: 'C6H6' }), row()]
    expect(batchPeakIonIn(ROW, rows)).toBe('ti-1')
  })

  it('keeps to the batch peak mechanism', () => {
    expect(batchPeakIonIn(ROW, [row({ ionization_mechanism_id: 'mech-na' })])).toBeNull()
  })

  it('passes over a row no target names', () => {
    const rows = [row({ target_ion_id: null }), row({ target_ion_id: 'ti-2' })]
    expect(batchPeakIonIn(ROW, rows)).toBe('ti-2')
  })

  // A batch peak a source names by its ion, with no formula.
  it('reads the ion formula where the batch names no formula', () => {
    const byIon = { ...ROW, consensus_formula: null }
    const rows = [row({ assigned_formula: null, ion_formula: 'C7H9+', target_ion_id: 'ti-3' })]
    expect(batchPeakIonIn(byIon, rows)).toBe('ti-3')
    // Another ion, with no formula either: the ion decides, not the formula.
    expect(batchPeakIonIn(byIon, [row({ assigned_formula: null, ion_formula: 'C6H7+' })])).toBe(
      null
    )
  })

  it('names none for a sample with no row of it, or a row that reads nothing', () => {
    expect(batchPeakIonIn(ROW, [])).toBeNull()
    expect(batchPeakIonIn(ROW, null)).toBeNull()
    expect(batchPeakIonIn(null, [row()])).toBeNull()
    const nothing = { ionization_mechanism_id: 'mech-h' }
    expect(batchPeakIonIn(nothing, [row({ assigned_formula: null, ion_formula: null })])).toBe(null)
  })
})

describe('openMatchEntry', () => {
  const READY = {
    scope: 'sample',
    target: true,
    sampleId: 's-1',
    ionId: 'ti-1',
    held: ['tc-1', 'tc-2'],
    focusedCollectionId: null
  }

  it('offers the entry on a target row, in the first collection that holds the ion', () => {
    expect(openMatchEntry(READY)).toEqual({
      disabled: false,
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-1'
    })
  })

  it('opens in the focused collection where it holds the ion', () => {
    expect(openMatchEntry({ ...READY, focusedCollectionId: 'tc-2' }).collectionId).toBe('tc-2')
    expect(openMatchEntry({ ...READY, focusedCollectionId: 'tc-7' }).collectionId).toBe('tc-1')
  })

  it('has no entry on a row no target names', () => {
    expect(openMatchEntry({ ...READY, target: false })).toBeNull()
  })

  it('has no entry for an ion in no collection of the batch', () => {
    expect(openMatchEntry({ ...READY, held: [] })).toBeNull()
  })

  it('is off in the batch scope with no sample focused, and says why', () => {
    expect(openMatchEntry({ ...READY, scope: 'batch', sampleId: null })).toEqual({
      disabled: true,
      why: OPEN_MATCH_WHY.noSample
    })
  })

  // Another sample may hold the species; this one does not name its ion.
  it('is off in the batch scope where the focused sample names no ion of it', () => {
    expect(openMatchEntry({ ...READY, scope: 'batch', ionId: null })).toEqual({
      disabled: true,
      why: OPEN_MATCH_WHY.noIon
    })
  })

  it("has no entry on This sample for a row that names no ion: it is the sample's own", () => {
    expect(openMatchEntry({ ...READY, ionId: null })).toBeNull()
  })

  it('is off while the collections are looked up', () => {
    for (const held of [undefined, null]) {
      expect(openMatchEntry({ ...READY, held })).toEqual({
        disabled: true,
        pending: true,
        why: OPEN_MATCH_WHY.pending
      })
    }
  })

  it('is off where the look up failed', () => {
    expect(openMatchEntry({ ...READY, held: new Error('down') })).toEqual({
      disabled: true,
      why: OPEN_MATCH_WHY.failed
    })
  })
})
