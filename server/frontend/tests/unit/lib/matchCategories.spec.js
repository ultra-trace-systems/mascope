import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { DEFAULT_THRESHOLDS, matchLegendHtml, matchSeverity } from '@/lib/matchCategories'

describe('matchSeverity', () => {
  it('maps an unknown category to neutral', () => {
    expect(matchSeverity(undefined)).toBe('secondary')
    expect(matchSeverity(3)).toBe('secondary')
  })
})

describe('matchLegendHtml', () => {
  const doc = new DOMParser().parseFromString(matchLegendHtml(), 'text/html')
  const rows = [...doc.querySelectorAll('.match-legend li')]

  it('draws one chip per category, in the colours the chip takes', () => {
    expect(rows.map((li) => li.querySelector('.p-tag').className)).toEqual([
      `p-tag p-component p-tag-${matchSeverity(2)}`,
      `p-tag p-component p-tag-${matchSeverity(1)}`,
      `p-tag p-component p-tag-${matchSeverity(0)}`
    ])
    expect(rows.map((li) => li.querySelector('.p-tag-label').textContent)).toEqual([
      'Probable',
      'Possible',
      'Below'
    ])
  })

  it('states the match parameters thresholds', () => {
    expect(DEFAULT_THRESHOLDS).toEqual({ probable: 0.8, possible: 0.7 })
    expect(rows.map((li) => li.textContent)).toEqual([
      'Probable score at or above 80 %',
      'Possible score from 70 % up to 80 %',
      'Below score under 70 %'
    ])
  })

  it('says what a bold chip means', () => {
    expect(doc.body.textContent).toContain('bold is a match of a Targets collection')
  })
})

// The legend states the matcher's defaults, which live in Python: read them
// there, so a retuned default cannot leave the legend stating the old one.
describe('DEFAULT_THRESHOLDS', () => {
  it('are the match parameters defaults', () => {
    const params = readFileSync(
      join(import.meta.dirname, '../../../../../libraries/match/src/mascope_match/params.py'),
      'utf8'
    )
    const constant = (name) => Number(params.match(new RegExp(`^${name} = ([0-9.]+)$`, 'm'))[1])
    expect(DEFAULT_THRESHOLDS).toEqual({
      probable: constant('DEFAULT_PROBABLE_MATCH_THRESHOLD'),
      possible: constant('DEFAULT_POSSIBLE_MATCH_THRESHOLD')
    })
  })
})
