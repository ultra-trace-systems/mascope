import { describe, expect, it } from 'vitest'

import {
  isPredicted,
  stampLabel,
  stampParentId,
  isotopologuesSummary,
  isotopologuesTooltip,
  sampleIsotopologuesSummary,
  sampleStampSummary,
  sampleStampTooltip,
  stampTooltip
} from '@/lib/batchIsotopologues'

const STAMP = {
  batch_peak_id: 'bp-parent',
  formula: 'C2H4O2',
  label: '81Br',
  ratio: 0.9728,
  judged: 6,
  holds: 6,
  share: 1,
  n_predicted: 4,
  n_picker: 2
}

const PARENT = {
  formula: 'C2H4O2',
  n_predicted: 5,
  n_found: 3,
  n_stamped: 1,
  predicted: [
    { label: '81Br', stamped: true, judged: 6, holds: 6, share: 1, verdict: 'stamped' },
    { label: '18O', stamped: false, reason: 'not_found', verdict: 'untestable' },
    { label: '15N', stamped: false, reason: 'unresolved', verdict: 'untestable' },
    { label: '34S', stamped: false, judged: 8, holds: 2, share: 0.25, verdict: 'not_stamped' },
    {
      label: '37Cl',
      stamped: false,
      reason: 'another_parent',
      verdict: 'stamped',
      taken_by: 'bp-x'
    }
  ]
}

describe('batchIsotopologues', () => {
  it('names the parent and the isotope of a stamped line', () => {
    expect(stampParentId({ stamped_isotopologue_of: STAMP })).toBe('bp-parent')
    expect(stampLabel({ stamped_isotopologue_of: STAMP })).toBe('81Br')
    expect(stampParentId({ stamped_isotopologue_of: null })).toBeNull()
    expect(stampParentId(null)).toBeNull()
    expect(stampLabel({})).toBe('')
  })

  it('tells a predicted stamp from one the peak picker found', () => {
    expect(isPredicted(STAMP)).toBe(true)
    expect(isPredicted({ ...STAMP, n_predicted: 0 })).toBe(false)
    expect(isPredicted(null)).toBe(false)
  })

  it('says whose isotopologue a line is, how well it held and where it came from', () => {
    expect(stampTooltip(STAMP)).toBe(
      'Stamped as the 81Br isotopologue of C2H4O2 (97.3% of its height): its height matched ' +
        'the predicted ratio in 6 of the 6 samples with enough signal to test it (100%). ' +
        "The batch alone found it in 4 samples; the sample's own run had already assigned it " +
        "as this line in 2. A stamped line can change the batch peak's identification level; " +
        'it does not change any tier.'
    )
    expect(stampTooltip({ ...STAMP, n_picker: 0 })).toMatch(
      /The batch alone found it, in all 4 samples: in none of them had the sample's own run assigned it as this line\./
    )
    expect(stampTooltip({ ...STAMP, n_predicted: 0 })).toMatch(
      /Each sample's own run had already assigned it as this line, in all 2 samples\./
    )
    expect(stampTooltip(null)).toBe('')
  })

  it('lists every isotope line predicted, found and stamped on the parent', () => {
    expect(isotopologuesSummary(PARENT)).toBe('1 of 5 isotope lines stamped')
    const text = isotopologuesTooltip(PARENT)
    expect(text).toMatch(/^Isotope lines predicted for C2H4O2: 1 of 5 isotope lines stamped\./)
    expect(text).toMatch(/81Br: stamped, at its predicted height in 6 of 6 samples \(100%\)\./)
    expect(text).toMatch(/18O: no batch peak at its predicted mass\./)
    expect(text).toMatch(/15N: not separated from another line at this resolution\./)
    expect(text).toMatch(/34S: not stamped, at its predicted height in only 2 of 8 samples\./)
    expect(text).toMatch(
      /37Cl: at its predicted height, but stamped as another compound's isotopologue\./
    )
    expect(text).toMatch(/it does not change any tier\.$/)
    expect(isotopologuesTooltip(null)).toBe('')
  })

  it('says when a found line could not be judged', () => {
    const record = {
      ...PARENT,
      predicted: [{ label: '34S', stamped: false, verdict: 'untestable', reason: 'few_spectra' }]
    }
    expect(isotopologuesTooltip(record)).toMatch(
      /34S: not stamped, too few samples have enough signal to test it\./
    )
  })

  it("says on a sample's row whose isotope line the batch reads its peak as", () => {
    const predicted = { ...STAMP, stamp_source: 'predicted' }
    expect(sampleStampSummary(predicted)).toBe(
      'Stamped by the batch as the 81Br isotopologue of C2H4O2 (found by the batch alone)'
    )
    expect(sampleStampSummary({ ...STAMP, stamp_source: 'picker' })).toBe(
      "Stamped by the batch as the 81Br isotopologue of C2H4O2 (also assigned by this sample's own run)"
    )
    expect(sampleStampSummary({ ...predicted, formula: null })).toBe(
      'Stamped by the batch as the 81Br isotopologue of another batch peak (found by the batch alone)'
    )
    expect(sampleStampSummary(null)).toBe('')
  })

  it("explains this sample's stamp before the batch's reading", () => {
    const text = sampleStampTooltip({ ...STAMP, stamp_source: 'predicted' })
    expect(text).toMatch(/^In this sample the run had not assigned the peak as this isotope line/)
    expect(text).toContain(stampTooltip(STAMP))
    expect(text).not.toMatch(/Click/)
    expect(sampleStampTooltip({ ...STAMP, stamp_source: 'picker' })).toMatch(
      /^In this sample the run had already assigned the peak as this isotope line/
    )
    expect(sampleStampTooltip(STAMP, { linked: true })).toMatch(/Click to select its main peak\.$/)
    expect(sampleStampTooltip(null)).toBe('')
  })

  it("counts the parent's stamped lines on its sample row", () => {
    expect(sampleIsotopologuesSummary(PARENT)).toBe('1 of 5 isotope lines stamped by the batch')
    expect(sampleIsotopologuesSummary(null)).toBe('')
  })
})
