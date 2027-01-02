import { describe, it, expect } from 'vitest'

import { escapePlotlyText, escapePlotlyValue } from '@/lib/charts/plotlyText.js'

describe('escapePlotlyText', () => {
  it('writes the entities of a tag, so Plotly draws it as text', () => {
    expect(escapePlotlyText('H<sub>2</sub>O')).toBe('H&lt;sub&gt;2&lt;/sub&gt;O')
  })

  it('escapes an ampersand, and an entity someone typed, once', () => {
    expect(escapePlotlyText('A & B &lt;')).toBe('A &amp; B &amp;lt;')
  })

  it('leaves quotes alone: Plotly does not decode their entities', () => {
    expect(escapePlotlyText(`"dry" & 'wet'`)).toBe(`"dry" &amp; 'wet'`)
  })

  it('is empty for a missing text', () => {
    expect(escapePlotlyText(null)).toBe('')
    expect(escapePlotlyText(undefined)).toBe('')
  })
})

describe('escapePlotlyValue', () => {
  it('keeps numbers, booleans and missing values as they are', () => {
    const values = [0, 2.5, true, false, null, undefined]
    expect(values.map(escapePlotlyValue)).toEqual(values)
  })

  it('escapes text, and a list an annotation holds', () => {
    expect(escapePlotlyValue('<b>a</b>')).toBe('&lt;b&gt;a&lt;/b&gt;')
    expect(escapePlotlyValue(['<b>a</b>'])).toBe('&lt;b&gt;a&lt;/b&gt;')
  })
})
