import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import {
  DEFAULT_THRESHOLDS,
  matchAlarm,
  matchLegendHtml,
  matchSeverity
} from '@/lib/matchCategories'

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

  it('says nothing of alarms on a list that cannot carry one', () => {
    expect(doc.querySelector('.match-legend-alarm')).toBeNull()
    expect(doc.body.textContent).not.toMatch(/alarm|bold/i)
  })

  it('explains the alarm mark on a list of a Screening collection', () => {
    const html = matchLegendHtml({ alarms: true })
    const alarmed = new DOMParser().parseFromString(html, 'text/html')
    const line = alarmed.querySelector('.match-legend-alarm')
    expect(line.querySelector('.ph-siren').getAttribute('aria-label')).toBe('Alarm')
    expect(line.textContent).toContain('a compound of a Screening collection matched')
    // The chips themselves are the same either way.
    expect(html.startsWith(matchLegendHtml())).toBe(true)
  })

  it('states other thresholds when given them', () => {
    const other = new DOMParser().parseFromString(
      matchLegendHtml({ thresholds: { probable: 0.8, possible: 0.5 } }),
      'text/html'
    )
    expect(other.querySelector('.match-legend li:nth-child(3)').textContent).toBe(
      'Below score under 50 %'
    )
  })
})

describe('matchAlarm', () => {
  it('alarms on an alarming match at the possible threshold or above', () => {
    expect(matchAlarm(2, true)).toBe(true)
    expect(matchAlarm(1, true)).toBe(true)
  })

  it('does not alarm below the possible threshold, nor without the flag', () => {
    expect(matchAlarm(0, true)).toBe(false)
    expect(matchAlarm(undefined, true)).toBe(false)
    for (const category of [0, 1, 2]) {
      expect(matchAlarm(category, false)).toBe(false)
      expect(matchAlarm(category, undefined)).toBe(false)
      expect(matchAlarm(category, null)).toBe(false)
    }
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
