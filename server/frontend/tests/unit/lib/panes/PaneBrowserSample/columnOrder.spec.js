import { describe, it, expect } from 'vitest'

import {
  STATUS_COLUMN,
  columnsAfterPick,
  columnsForTab,
  isInternalColumn,
  reorderColumns,
  withStatusColumn,
  withStatusColumnIf
} from '@/lib/panes/PaneBrowserSample/columnOrder.js'

const column = (field, kind = 'standard') => ({ field, kind, label: field, type: 'string' })
const fields = (columns) => columns.map((c) => c.field)

describe('withStatusColumn', () => {
  it('puts the badge right after the sample name', () => {
    const columns = [column('index'), column('sample_item_name'), column('filter_id')]
    expect(fields(withStatusColumn(columns))).toEqual([
      'index',
      'sample_item_name',
      'assignment_status',
      'filter_id'
    ])
  })

  it('puts it first when the name is not shown', () => {
    expect(fields(withStatusColumn([column('index')]))).toEqual(['assignment_status', 'index'])
  })

  // A configuration that already places the badge - wherever the user put it,
  // or wherever a stored one had it - is left alone, list identity included.
  it('leaves a list that has one alone', () => {
    const columns = [{ ...STATUS_COLUMN }, column('sample_item_name')]
    expect(withStatusColumn(columns)).toBe(columns)
  })

  it('does not mutate the list it is given', () => {
    const columns = [column('sample_item_name')]
    withStatusColumn(columns)
    expect(fields(columns)).toEqual(['sample_item_name'])
  })
})

describe('withStatusColumnIf', () => {
  it('places the badge where peak assignment is on', () => {
    const columns = [column('sample_item_name'), column('filter_id')]
    expect(fields(withStatusColumnIf(columns, true))).toEqual([
      'sample_item_name',
      'assignment_status',
      'filter_id'
    ])
  })

  // A configuration stored while assignment was on still names the badge; a
  // deployment with it off has no status to show in it.
  it('drops a stored badge where peak assignment is off', () => {
    const columns = [column('sample_item_name'), { ...STATUS_COLUMN }, column('filter_id')]
    expect(fields(withStatusColumnIf(columns, false))).toEqual(['sample_item_name', 'filter_id'])
    expect(fields(columns)).toContain('assignment_status')
  })

  it('leaves a list without the badge alone where peak assignment is off', () => {
    const columns = [column('sample_item_name')]
    expect(withStatusColumnIf(columns, false)).toBe(columns)
  })
})

describe('reorderColumns', () => {
  const columns = [column('a'), column('b'), column('c'), column('d')]
  // Two fixed badge columns precede the list on screen.
  const LEADING = 2

  it("maps the table's indices past the fixed columns", () => {
    // Column 'a' (displayed third) dragged to where 'c' is (displayed fifth).
    expect(fields(reorderColumns(columns, 2, 4, LEADING))).toEqual(['b', 'c', 'a', 'd'])
    // And back the other way.
    expect(fields(reorderColumns(columns, 5, 2, LEADING))).toEqual(['d', 'a', 'b', 'c'])
  })

  it('lands a drop in front of the fixed columns in the first slot', () => {
    expect(fields(reorderColumns(columns, 4, 0, LEADING))).toEqual(['c', 'a', 'b', 'd'])
  })

  it('changes nothing for a drag that starts on a fixed column, or goes nowhere', () => {
    expect(reorderColumns(columns, 1, 3, LEADING)).toBe(columns)
    expect(reorderColumns(columns, 3, 3, LEADING)).toBe(columns)
    expect(reorderColumns(columns, 9, 3, LEADING)).toBe(columns)
  })

  it('does not mutate the list it is given', () => {
    reorderColumns(columns, 2, 4, LEADING)
    expect(fields(columns)).toEqual(['a', 'b', 'c', 'd'])
  })
})

describe('isInternalColumn', () => {
  it('holds a field of the record ending in _id internal, filter_id included', () => {
    for (const field of ['sample_item_id', 'sample_file_id', 'agent_id', 'filter_id']) {
      expect(isInternalColumn(column(field)), field).toBe(true)
    }
  })

  it('holds the fields a user reads not internal', () => {
    for (const field of ['sample_item_name', 'index', 'polarity', 'idle', 'id_note']) {
      expect(isInternalColumn(column(field)), field).toBe(false)
    }
  })

  // A custom attribute is named by the user, and the badge is the table's own.
  it('never holds a custom attribute or the status badge internal', () => {
    expect(isInternalColumn(column('lims_id', 'custom'))).toBe(false)
    expect(isInternalColumn({ ...STATUS_COLUMN })).toBe(false)
  })
})

describe('columnsForTab', () => {
  const columns = [
    column('sample_item_name'),
    column('sample_file_id'),
    { ...STATUS_COLUMN },
    column('filter_id'),
    column('lims_id', 'custom')
  ]

  it('lists under All the columns a user reads', () => {
    expect(fields(columnsForTab(columns, 'All', []))).toEqual([
      'sample_item_name',
      'assignment_status',
      'lims_id'
    ])
  })

  it('lists under Advanced the internal ones', () => {
    expect(fields(columnsForTab(columns, 'Advanced', []))).toEqual(['sample_file_id', 'filter_id'])
  })

  it('lists under Selected the shown ones, internal ones included', () => {
    const selected = [column('filter_id'), column('sample_item_name')]
    expect(fields(columnsForTab(columns, 'Selected', selected))).toEqual([
      'sample_item_name',
      'filter_id'
    ])
  })

  // Before the stored configuration is read, nothing is shown yet.
  it('lists nothing under Selected before there is a selection', () => {
    expect(columnsForTab(columns, 'Selected')).toEqual([])
  })
})

describe('columnsAfterPick', () => {
  // Shown: two columns the list does not show (`b`, `x_id`) around listed ones.
  const before = [column('a'), column('x_id'), column('b'), column('c')]
  const listed = [column('a'), column('c'), column('d'), column('e')]

  it('keeps a shown column the list does not show, whatever the value', () => {
    expect(fields(columnsAfterPick(before, listed, []))).toEqual(['x_id', 'b'])
    expect(fields(columnsAfterPick(before, listed, listed))).toEqual([
      'a',
      'x_id',
      'b',
      'c',
      'd',
      'e'
    ])
  })

  it('shows exactly the listed columns the value holds', () => {
    // A Shift range over c..d: a goes, c stays, d comes.
    expect(fields(columnsAfterPick(before, listed, [column('c'), column('d')]))).toEqual([
      'x_id',
      'b',
      'c',
      'd'
    ])
  })

  it('reads a value naming an unlisted column as no say over it', () => {
    // A click hands back the whole list with one change; an unlisted column in
    // it is neither added nor moved.
    const value = [column('z'), column('c'), column('a')]
    expect(fields(columnsAfterPick(before, listed, value))).toEqual(['a', 'x_id', 'b', 'c'])
  })

  it('keeps the place of a column shown before and appends a new one', () => {
    // The value's order is not the table's: a header drag set the table's.
    const value = [column('e'), column('c'), column('a'), column('d')]
    expect(fields(columnsAfterPick(before, listed, value))).toEqual([
      'a',
      'x_id',
      'b',
      'c',
      'e',
      'd'
    ])
  })

  it('appends a column the value names twice once', () => {
    expect(fields(columnsAfterPick([], listed, [column('d'), column('d')]))).toEqual(['d'])
  })

  it('reads a null value as none of the listed columns', () => {
    expect(fields(columnsAfterPick(before, listed, null))).toEqual(['x_id', 'b'])
  })

  it('keeps the shown column objects as they are', () => {
    const shown = [{ ...column('a'), label: 'Stored' }]
    expect(columnsAfterPick(shown, listed, [column('a')])[0]).toBe(shown[0])
  })
})
