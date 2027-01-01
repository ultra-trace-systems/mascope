import { describe, expect, it } from 'vitest'

import {
  TONE_HOLDS,
  TONE_REFUTES,
  TONE_UNREAD,
  checkTags,
  checksRank,
  checksSummary,
  checksTooltip
} from '@/lib/batchChecks'

const lock = (verdict, extra = {}) => ({
  element: 'Cl',
  label: '37Cl',
  n_ion: 1,
  n_neutral: 1,
  judged: 6,
  holds: 6,
  share: 1,
  offset_error_ppm: 0.2,
  window_ppm: 1,
  verdict,
  reason: null,
  ...extra
})
const twin = (verdict, extra = {}) => ({ judged: 6, present: 6, excess: 1, verdict, ...extra })
const pair = (verdict, extra = {}) => ({
  partner_channel: '[M+CH4N2O+H]+',
  r: 0.82,
  n_spectra: 24,
  verdict,
  reason: null,
  ...extra
})

describe('batch checks tags', () => {
  it('tags each fact the record carries, in a fixed order', () => {
    const tags = checkTags({
      neutral_pair: pair('established'),
      halogen_lock: lock('locked'),
      label_twin: twin('present')
    })
    expect(tags.map((tag) => [tag.key, tag.label, tag.tone])).toEqual([
      ['halogen_lock', 'Cl lock', TONE_HOLDS],
      ['label_twin', '14N twin', TONE_HOLDS],
      ['neutral_pair', 'pair co-varies', TONE_HOLDS]
    ])
  })

  it.each([
    [{ halogen_lock: lock('silicon') }, 'Si, not Cl', TONE_REFUTES],
    [{ halogen_lock: lock('not_locked', { reason: 'ratio' }) }, 'no Cl lock', TONE_REFUTES],
    [{ halogen_lock: lock('untestable', { element: 'Br' }) }, 'Br lock?', TONE_UNREAD],
    [{ label_twin: twin('absent') }, 'no 14N twin', TONE_REFUTES],
    [{ label_twin: twin('untestable') }, '14N twin?', TONE_UNREAD],
    [{ neutral_pair: pair('not_established') }, 'pair apart', TONE_REFUTES],
    [{ neutral_pair: pair('untestable') }, 'pair?', TONE_UNREAD]
  ])('reads %o as %s', (record, label, tone) => {
    expect(checkTags(record)).toEqual([expect.objectContaining({ label, tone })])
  })

  it('has nothing for no record', () => {
    expect(checkTags(null)).toEqual([])
    expect(checksSummary(null)).toBe('')
    expect(checksTooltip(null)).toBe('')
    expect(checksTooltip({ formula: 'X' })).toBe('')
  })

  it('ranks the facts that hold over those that refute, none read as null', () => {
    expect(checksRank({ halogen_lock: lock('locked'), label_twin: twin('present') })).toBe(2)
    expect(checksRank({ halogen_lock: lock('locked'), label_twin: twin('absent') })).toBe(0)
    expect(checksRank({ label_twin: twin('untestable') })).toBe(0)
    expect(checksRank({ neutral_pair: pair('not_established') })).toBe(-1)
    expect(checksRank(null)).toBeNull()
  })

  it("sums the facts up for the inspector's line", () => {
    expect(checksSummary({ halogen_lock: lock('locked'), neutral_pair: pair('untestable') })).toBe(
      'Batch facts: Cl lock, pair?'
    )
  })
})

describe('batch checks tooltip', () => {
  const said = (record) => checksTooltip(record)

  it('says what a lock holds, and whose the atoms are', () => {
    expect(said({ halogen_lock: lock('locked') })).toBe(
      'Halogen lock: its 37Cl line is at the exact spacing, and at the height expected for ' +
        '1 chlorine atom in 6 of the 6 samples with enough signal to test it ' +
        '(1 chlorine atom in the compound). ' +
        'These checks change no tier, but a halogen lock or a 14N twin can give the batch ' +
        'peak a stronger identification level.'
    )
    expect(
      said({ halogen_lock: lock('locked', { element: 'Br', label: '81Br', n_neutral: 0 }) })
    ).toMatch(
      /expected for 1 bromine atom in 6.*\(the bromine is the reagent's, not the compound's\)/
    )
  })

  it.each([
    ['silicon', null, /the line is silicon's/],
    ['not_locked', 'not_found', /the batch has no peak at the mass of its 37Cl line/],
    ['not_locked', 'another_parent', /another compound's isotope line/],
    ['not_locked', 'offset', /0\.2 ppm off the exact spacing, outside the batch's 1 ppm window/],
    [
      'not_locked',
      'ratio',
      /at the height expected for 1 chlorine atom in only 6 of the 6 samples with enough signal/
    ],
    ['untestable', 'both_halogens', /chlorine and bromine, whose lines fall in one M\+2 peak/],
    ['untestable', 'unresolved', /not separated from another line/],
    ['untestable', 'silicon_untestable', /too few samples show the 29Si line/],
    [
      'untestable',
      'no_offset',
      /none of the samples where its 37Cl line was stamped for this compound still has both peaks, so its spacing could not be measured\./
    ],
    ['untestable', 'few_spectra', /too few samples have enough signal to test its 37Cl line/]
  ])('reads a %s lock (%s) in words', (verdict, reason, words) => {
    expect(said({ halogen_lock: lock(verdict, { reason }) })).toMatch(words)
  })

  it('says where a twin stands, and how far its 14N line runs above the impurity', () => {
    expect(said({ label_twin: twin('present') })).toMatch(
      /is at its expected height or above in 6 of the 6 samples where it would be detectable\./
    )
    expect(said({ label_twin: twin('present', { excess: 3.04 }) })).toMatch(
      /detectable, at a median of 3 times that height\./
    )
    expect(said({ label_twin: twin('absent', { present: 1 }) })).toMatch(
      /missing from 5 of the 6 samples where it would be detectable, so this ion does not carry the label/
    )
    expect(said({ label_twin: twin('present', { impurity_factor: 0.41 }) })).toMatch(
      /The expected height is the one the reagent's own ions show in this batch, 41% of what the label purity of the ionization setup gives\./
    )
    expect(said({ label_twin: twin('present') })).not.toMatch(/reagent's own ions/)
    expect(said({ label_twin: twin('untestable', { judged: 2 }) })).toMatch(
      /would be detectable in too few samples \(2\)/
    )
  })

  it('reads a pair with its r', () => {
    expect(said({ neutral_pair: pair('established') })).toMatch(
      /\[M\+CH4N2O\+H\]\+ peak co-varies with this one across the batch: r 0\.82 over 24 spectra/
    )
    expect(said({ neutral_pair: pair('not_established', { r: 0.1 }) })).toMatch(
      /does not co-vary with this one: r 0\.10/
    )
    expect(said({ neutral_pair: pair('untestable', { reason: 'flat', r: null }) })).toMatch(
      /hardly varies across the batch/
    )
    expect(said({ neutral_pair: pair('untestable', { reason: 'few_spectra' }) })).toMatch(
      /are together in too few spectra/
    )
  })
})
