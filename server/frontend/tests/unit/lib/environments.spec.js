import { describe, expect, it } from 'vitest'

import {
  KEY_PATTERN,
  environmentBody,
  environmentForm,
  formProblem,
  keyFromLabel
} from '@/lib/environments'

// The environment registry's form helpers: a key suggested from a label in
// the server's alphabet, a request body with only what changed, and the gaps
// the server would refuse.

describe('keyFromLabel', () => {
  it.each([
    ['Boreal forest', 'boreal-forest'],
    ['Chamber: monoterpene oxidation', 'chamber-monoterpene-oxidation'],
    ['  Rhône  valley ', 'rhone-valley'],
    ['2026 coastal site', 'coastal-site'],
    ['', '']
  ])('%j -> %j', (label, key) => {
    expect(keyFromLabel(label)).toBe(key)
    if (key) expect(KEY_PATTERN.test(key)).toBe(true)
  })

  it('stays within 64 characters and ends on no hyphen', () => {
    const key = keyFromLabel(`${'a'.repeat(63)} b`)
    expect(key.length).toBeLessThanOrEqual(64)
    expect(key.endsWith('-')).toBe(false)
  })
})

describe('environmentBody', () => {
  const original = {
    key: 'boreal-forest',
    label: 'Boreal forest',
    chemistry_context: 'ambient-air',
    regimes: ['monoterpene_ox', 'biogenic_soa']
  }

  it('sends every attribute for a new one, regimes in the vocabulary order', () => {
    const form = { key: ' x ', label: ' X ', chemistryContext: null, regimes: ['b', 'a'] }
    expect(environmentBody(form, null, ['a', 'b'])).toEqual({
      key: 'x',
      label: 'X',
      chemistry_context: null,
      regimes: ['a', 'b']
    })
  })

  it('sends nothing when the same regimes are ticked in another order', () => {
    const form = environmentForm(original)
    form.regimes = ['biogenic_soa', 'monoterpene_ox']
    expect(environmentBody(form, original, ['biogenic_soa', 'monoterpene_ox'])).toEqual({})
  })

  it('sends only the change', () => {
    const form = environmentForm(original)
    form.label = 'Boreal'
    form.chemistryContext = ''
    expect(environmentBody(form, original)).toEqual({ label: 'Boreal', chemistry_context: null })
  })
})

describe('formProblem', () => {
  it('asks for a key in the alphabet when creating, and a label', () => {
    expect(formProblem({ key: 'Bad', label: 'x' }, true)).toContain('hyphens')
    expect(formProblem({ key: 'bad--key', label: 'x' }, true)).toContain('hyphens')
    expect(formProblem({ key: 'good-key', label: ' ' }, true)).toBe('An environment needs a label.')
    expect(formProblem({ key: 'Bad', label: 'x' }, false)).toBeNull()
    expect(formProblem({ key: 'good-key', label: 'x' }, true)).toBeNull()
  })
})
