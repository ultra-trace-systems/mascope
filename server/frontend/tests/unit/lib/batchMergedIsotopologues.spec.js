import { describe, expect, it } from 'vitest'

import {
  strippedLabel,
  strippedLinesCount,
  strippedLinesSummary,
  strippedLinesTooltip,
  strippedParentId,
  strippedTooltip
} from '@/lib/batchMergedIsotopologues'

const RECORD = {
  batch_peak_id: 'bp-p',
  formula: 'C10H16O4',
  label: '13C',
  ratio: 0.1093,
  spectra: 6,
  median_factor: 0.97,
  above: 0,
  displaced: { formula: 'C9H12N2O2' }
}

const PARENT = {
  formula: 'C10H16O4',
  n_lines: 2,
  lines: [
    { label: '13C', displaced_formula: 'C9H12N2O2', median_factor: 0.97, spectra: 6 },
    { label: '18O', displaced_formula: null, median_factor: 1.2, spectra: 1 }
  ]
}

describe('batchMergedIsotopologues', () => {
  it('reads the parent and the line off a stripped row', () => {
    const row = { merged_isotopologue_of: RECORD }
    expect(strippedParentId(row)).toBe('bp-p')
    expect(strippedLabel(row)).toBe('13C')
    expect(strippedParentId({})).toBeNull()
    expect(strippedLabel(null)).toBe('')
  })

  it("says whose line a stripped row is, what its samples' runs read and how it held", () => {
    expect(strippedTooltip(RECORD)).toBe(
      'Stripped row: the batch reassigned this peak as the 13C isotopologue of C10H16O4 ' +
        "(10.9% of its height). The samples' runs had assigned it as C9H12N2O2, but across " +
        'the batch its height is 0.97 times what that isotope line predicts (the median over ' +
        '6 samples, none above twice the prediction). ' +
        "In its samples it is now that compound's isotope line."
    )
    expect(strippedTooltip({ ...RECORD, above: 1, displaced: null })).toContain(
      'as a compound of its own'
    )
    expect(strippedTooltip({ ...RECORD, above: 1 })).toContain(
      '1 of them above twice the prediction'
    )
    expect(strippedTooltip(null)).toBe('')
  })

  it('counts and lists the rows a parent took', () => {
    expect(strippedLinesCount(PARENT)).toBe(2)
    expect(strippedLinesCount({ lines: [{}] })).toBe(1)
    expect(strippedLinesCount(null)).toBe(0)
    expect(strippedLinesSummary(PARENT)).toBe(
      "2 rows stripped and reassigned as this compound's isotope lines"
    )
    expect(strippedLinesSummary({ n_lines: 1 })).toBe(
      "1 row stripped and reassigned as this compound's isotope lines"
    )
    expect(strippedLinesTooltip(PARENT)).toBe(
      "2 rows stripped and reassigned as this compound's isotope lines: " +
        '13C: was assigned C9H12N2O2; 0.97 times its predicted height (the median over 6 samples). ' +
        '18O: was a compound of its own; 1.2 times its predicted height (the median over 1 sample). ' +
        'Unfold the isotopologues to see them under it.'
    )
    expect(strippedLinesTooltip(null)).toBe('')
  })
})
