import { describe, it, expect } from 'vitest'

import {
  METADATA_KIND,
  editorValue,
  formatInstant,
  formatMetadataValue,
  metadataAxis,
  metadataColumnField,
  metadataColumns,
  metadataKeyOf,
  metadataLabel,
  metadataWrite,
  metadataXValue
} from '@/lib/acquisitionMetadata'

const FIELDS = [
  { key: 'site', label: 'Site', type: 'text' },
  { key: 'depth', label: 'Depth', type: 'number', unit: 'm' },
  { key: 'sampled', label: 'Sampled', type: 'datetime' },
  { key: 'kind', label: 'Kind', type: 'enum', allowed_values: ['sample', 'blank'] },
  { key: 'environment', label: 'Environment', type: 'tags', allowed_values: ['forest', 'coast'] },
  { key: 'labels', label: 'Labels', type: 'tags', allowed_values: [] },
  { key: 'old', label: 'Old', type: 'text', retired: true },
  { key: 'older', label: 'Older', type: 'text', retired: true }
]
const field = (key) => FIELDS.find((f) => f.key === key)

describe('the shared columns', () => {
  it('offers every field of the registry, typed and labelled with its unit', () => {
    const columns = metadataColumns(FIELDS, [])
    expect(columns.map((c) => c.key)).toEqual([
      'site',
      'depth',
      'sampled',
      'kind',
      'environment',
      'labels'
    ])
    expect(columns[1]).toEqual({
      field: 'acquisition_metadata.depth',
      kind: METADATA_KIND,
      key: 'depth',
      label: 'Depth (m)',
      type: 'number'
    })
  })

  it('keeps a retired field only where a sample still carries it', () => {
    const samples = [{ acquisition_metadata: { old: 'kept' } }, { acquisition_metadata: {} }]
    const keys = metadataColumns(FIELDS, samples).map((c) => c.key)
    expect(keys).toContain('old')
    expect(keys).not.toContain('older')
  })

  it('shows a key the registry lacks as text, after the registry', () => {
    const samples = [{ acquisition_metadata: { zeta: 1, alpha: 'a' } }]
    const columns = metadataColumns(FIELDS.slice(0, 1), samples)
    expect(columns.map((c) => [c.key, c.type, c.label])).toEqual([
      ['site', 'text', 'Site'],
      ['alpha', 'text', 'alpha'],
      ['zeta', 'text', 'zeta']
    ])
  })

  it('names a column by the path to its value, which no attribute can take', () => {
    expect(metadataColumnField('site')).toBe('acquisition_metadata.site')
    expect(metadataKeyOf('acquisition_metadata.site')).toBe('site')
    expect(metadataKeyOf('site')).toBe('site')
    expect(metadataLabel({ label: 'Site' })).toBe('Site')
  })
})

describe('a cell', () => {
  it('shows each type as a person reads it', () => {
    expect(formatMetadataValue('text', 'Station 1')).toBe('Station 1')
    expect(formatMetadataValue('number', 2.5)).toBe('2.5')
    expect(formatMetadataValue('number', 0)).toBe('0')
    expect(formatMetadataValue('tags', ['forest', 'coast'])).toBe('forest, coast')
    expect(formatMetadataValue('datetime', '2026-06-01T09:00:00+00:00')).toBe(
      '2026-06-01 09:00 UTC'
    )
    expect(formatMetadataValue('text', null)).toBe('')
    expect(formatMetadataValue('text', undefined)).toBe('')
  })

  it('shows an instant in UTC, with its seconds where it has any', () => {
    expect(formatInstant('2026-06-01T12:00:30+03:00')).toBe('2026-06-01 09:00:30 UTC')
    expect(formatInstant('not a date')).toBe('not a date')
  })

  it('opens its editor on the value, in the editor of the type', () => {
    expect(editorValue(field('environment'), ['forest'])).toEqual(['forest'])
    expect(editorValue(field('environment'), undefined)).toEqual([])
    expect(editorValue(field('labels'), ['a', 'b'])).toBe('a, b')
    expect(editorValue(field('depth'), 3)).toBe(3)
    expect(editorValue(field('depth'), undefined)).toBeNull()
    expect(editorValue(field('sampled'), '2026-06-01T09:00:00+00:00')).toBe('2026-06-01 09:00')
    expect(editorValue(field('sampled'), null)).toBe('')
    expect(editorValue(field('site'), 'Station 1')).toBe('Station 1')
  })
})

describe('an edit', () => {
  it('sets the value, typed', () => {
    expect(metadataWrite(field('site'), '  Station 1 ')).toEqual({ values: { site: 'Station 1' } })
    expect(metadataWrite(field('depth'), '2.5')).toEqual({ values: { depth: 2.5 } })
    expect(metadataWrite(field('depth'), 0)).toEqual({ values: { depth: 0 } })
    expect(metadataWrite(field('kind'), 'blank')).toEqual({ values: { kind: 'blank' } })
    expect(metadataWrite(field('environment'), ['forest'])).toEqual({
      values: { environment: ['forest'] }
    })
    expect(metadataWrite(field('labels'), 'a, b,, a')).toEqual({ values: { labels: ['a', 'b'] } })
  })

  it('sends a date and time as the cell shows it, in UTC', () => {
    expect(metadataWrite(field('sampled'), '2026-06-01 12:00')).toEqual({
      values: { sampled: '2026-06-01T12:00' }
    })
    expect(metadataWrite(field('sampled'), '2026-06-01T12:00+03:00')).toEqual({
      values: { sampled: '2026-06-01T12:00+03:00' }
    })
  })

  it('unsets the field when the editor is emptied, so it inherits again', () => {
    for (const [key, input] of [
      ['site', '   '],
      ['site', null],
      ['depth', ''],
      ['kind', null],
      ['environment', []],
      ['labels', ' , ']
    ]) {
      expect(metadataWrite(field(key), input)).toEqual({ unset: [key] })
    }
  })

  it('says why an input is no value of the field, and sends nothing', () => {
    expect(metadataWrite(field('depth'), 'deep').error).toBe('Depth takes a number.')
    expect(metadataWrite(field('sampled'), 'yesterday').error).toMatch(/takes a date and time/)
  })
})

describe('the overview chart', () => {
  it('gives numbers a linear axis, instants a date axis, the rest categories', () => {
    expect(metadataAxis('number')).toBe('linear')
    expect(metadataAxis('datetime')).toBe('date')
    expect(metadataAxis('text')).toBe('category')
    expect(metadataAxis('enum')).toBe('category')
    expect(metadataAxis('tags')).toBe('category')
  })

  it("plots a sample's value, tags joined, and nothing where it has none", () => {
    const sample = { acquisition_metadata: { depth: 0, environment: ['forest', 'coast'] } }
    expect(metadataXValue(sample, 'depth')).toBe(0)
    expect(metadataXValue(sample, 'environment')).toBe('forest, coast')
    expect(metadataXValue(sample, 'site')).toBeNull()
    expect(metadataXValue({}, 'site')).toBeNull()
  })
})
