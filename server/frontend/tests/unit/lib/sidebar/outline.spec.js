import { describe, it, expect } from 'vitest'

import {
  batchTime,
  dayLabel,
  groupByMonth,
  monthKey,
  monthLabel,
  nodeState,
  sortBatches,
  sortDatasets,
  tabStop,
  treeKey,
  visibleNodes
} from '@/lib/sidebar/outline'

const batch = (id, name, first = null, created = '2026-01-01T00:00:00Z') => ({
  sample_batch_id: id,
  sample_batch_name: name,
  first_sample_datetime_utc: first,
  sample_batch_utc_created: created
})

describe('the outline order', () => {
  it('lists datasets by name, A to Z, numbers read as numbers', () => {
    const names = sortDatasets([
      { dataset_name: 'Study 10' },
      { dataset_name: 'study 2' },
      { dataset_name: 'Alpha' }
    ]).map((d) => d.dataset_name)

    expect(names).toEqual(['Alpha', 'study 2', 'Study 10'])
  })

  // The batch table opened on name, descending: a name that starts with a
  // date lists the newest first.
  it('lists batches by name, descending', () => {
    const names = sortBatches([
      batch('a', '2026-11-03 run'),
      batch('b', '2026-12-01 run'),
      batch('c', '2026-11-20 run')
    ]).map((b) => b.sample_batch_name)

    expect(names).toEqual(['2026-12-01 run', '2026-11-20 run', '2026-11-03 run'])
  })

  it('leaves the list it is given alone', () => {
    const list = [batch('a', 'A'), batch('b', 'B')]
    sortBatches(list)
    expect(list.map((b) => b.sample_batch_id)).toEqual(['a', 'b'])
    expect(sortBatches(null)).toEqual([])
  })
})

describe('the months of an acquisition workspace', () => {
  it('reads a batch by its first sample, or when it was made without one', () => {
    expect(batchTime(batch('a', 'A', '2026-12-02T10:00:00Z'))).toBe('2026-12-02T10:00:00Z')
    expect(batchTime(batch('a', 'A', null, '2026-10-01T00:00:00Z'))).toBe('2026-10-01T00:00:00Z')
    expect(batchTime({})).toBeNull()
  })

  it('names a month in words', () => {
    expect(monthKey('2026-12-15T12:00:00')).toBe('2026-12')
    expect(monthKey(null)).toBeNull()
    expect(monthKey('not a time')).toBeNull()
    expect(monthLabel('2026-12')).toBe('December 2026')
    expect(monthLabel(null)).toBe('Undated')
  })

  it('groups the newest month first, and the newest batch first in a month', () => {
    const groups = groupByMonth([
      batch('nov-a', 'N1', '2026-11-03T12:00:00'),
      batch('dec-a', 'D1', '2026-12-01T12:00:00'),
      batch('nov-b', 'N2', '2026-11-20T12:00:00'),
      batch('oct', 'O', null, '2026-10-05T12:00:00'),
      batch('dec-b', 'D2', '2026-12-09T12:00:00')
    ])

    expect(groups.map((g) => [g.label, g.batches.map((b) => b.sample_batch_id)])).toEqual([
      ['December 2026', ['dec-b', 'dec-a']],
      ['November 2026', ['nov-b', 'nov-a']],
      ['October 2026', ['oct']]
    ])
  })

  it('puts a batch with no time at all last, on its own', () => {
    const groups = groupByMonth([
      { sample_batch_id: 'x', sample_batch_name: 'X' },
      batch('dec', 'D', '2026-12-01T12:00:00')
    ])

    expect(groups.map((g) => g.key)).toEqual(['2026-12', null])
    expect(groups[1].label).toBe('Undated')
  })

  it('groups nothing into nothing', () => {
    expect(groupByMonth([])).toEqual([])
    expect(groupByMonth(null)).toEqual([])
  })
})

// Under its month's node a batch is read by its day and the rest of its
// name: the month says the rest of the date.
describe("a batch's label under its month", () => {
  it.each([
    ['2025-08-11 Bromide m/z 82-750', '2025-08', '11 - Bromide m/z 82-750'],
    ['2025-08-11_Uronium', '2025-08', '11 - Uronium'],
    ['2025-08-11', '2025-08', '11'],
    // Dated in another month (its first sample came later), or not dated.
    ['2025-07-31 Bromide', '2025-08', '2025-07-31 Bromide'],
    ['Blank run', '2025-08', 'Blank run'],
    // Not a date: more digits, or a time straight after it.
    ['2025-08-110 Bromide', '2025-08', '2025-08-110 Bromide'],
    ['2025-08-11:30 Bromide', '2025-08', '2025-08-11:30 Bromide'],
    // The undated group says no month.
    ['2025-08-11 Bromide', null, '2025-08-11 Bromide']
  ])('reads %s in %s as %s', (name, key, label) => {
    expect(dayLabel(name, key)).toBe(label)
  })
})

describe('the focused chain', () => {
  it('marks the open batch, and its dataset as part of the chain', () => {
    const focus = { datasetId: 'd1', batchId: 'b1' }

    expect(nodeState('batch', 'b1', focus)).toBe('current')
    expect(nodeState('batch', 'b2', focus)).toBeNull()
    expect(nodeState('dataset', 'd1', focus)).toBe('chain')
    expect(nodeState('dataset', 'd2', focus)).toBeNull()
  })

  it('marks the dataset itself with no batch open', () => {
    const focus = { datasetId: 'd1', batchId: null }

    expect(nodeState('dataset', 'd1', focus)).toBe('current')
    expect(nodeState('batch', 'b1', focus)).toBeNull()
  })

  it('marks nothing with nothing focused', () => {
    const focus = { datasetId: null, batchId: null }

    expect(nodeState('dataset', null, focus)).toBeNull()
    expect(nodeState('batch', null, focus)).toBeNull()
  })
})

// The keys know the nodes as a list, not as datasets, months and batches: a
// tree of four levels, any of them open or closed, walks the same.
describe('the tree keys', () => {
  const leaf = (key, state = null) => ({ key, state })
  const branch = (key, expanded, children, state = null) => ({ key, expanded, children, state })
  const TREE = [
    branch(
      'a',
      true,
      [
        branch('a1', true, [branch('a1x', true, [leaf('a1x-i'), leaf('a1x-ii', 'current')])]),
        branch('a2', false, [leaf('a2-i')])
      ],
      'chain'
    ),
    branch('b', false, [leaf('b-i')]),
    branch('c', true, [])
  ]
  const visible = visibleNodes(TREE)
  const press = (key, pressed) => treeKey(visible, key, pressed)

  it('lists the nodes on screen top to bottom, with their parents and levels', () => {
    expect(
      visible.map(({ node, parent, level }) => [node.key, parent?.key ?? null, level])
    ).toEqual([
      ['a', null, 1],
      ['a1', 'a', 2],
      ['a1x', 'a1', 3],
      ['a1x-i', 'a1x', 4],
      ['a1x-ii', 'a1x', 4],
      ['a2', 'a', 2],
      ['b', null, 1],
      ['c', null, 1]
    ])
  })

  it('steps with Up and Down, and goes to the ends with Home and End', () => {
    expect(press('a1x-ii', 'ArrowDown')).toEqual({ focus: 'a2' })
    expect(press('a2', 'ArrowUp')).toEqual({ focus: 'a1x-ii' })
    expect(press('c', 'ArrowDown')).toBeNull()
    expect(press('a', 'ArrowUp')).toBeNull()
    expect(press('a1x', 'Home')).toEqual({ focus: 'a' })
    expect(press('a1x', 'End')).toEqual({ focus: 'c' })
  })

  it('opens with Right, then steps to the first child; none for a leaf or an empty node', () => {
    expect(press('a2', 'ArrowRight')).toEqual({ toggle: TREE[0].children[1] })
    expect(press('a1', 'ArrowRight')).toEqual({ focus: 'a1x' })
    expect(press('a1x-i', 'ArrowRight')).toBeNull()
    expect(press('c', 'ArrowRight')).toBeNull()
  })

  it('closes with Left, then steps to the parent; none at the top', () => {
    expect(press('a1x', 'ArrowLeft')).toEqual({ toggle: TREE[0].children[0].children[0] })
    expect(press('a1x-ii', 'ArrowLeft')).toEqual({ focus: 'a1x' })
    expect(press('a2', 'ArrowLeft')).toEqual({ focus: 'a' })
    expect(press('b', 'ArrowLeft')).toBeNull()
  })

  it('selects with Enter and Space, and does nothing for another key or a node gone', () => {
    expect(press('b', 'Enter')).toEqual({ select: TREE[1] })
    expect(press('a1x-i', ' ')).toEqual({ select: visible[3].node })
    expect(press('b', 'a')).toBeNull()
    expect(press('b-i', 'ArrowDown')).toBeNull()
  })

  it('puts the tab stop on the last focused node, else the current, the chain, the first', () => {
    expect(tabStop(visible, 'a2')).toBe('a2')
    expect(tabStop(visible, 'b-i')).toBe('a1x-ii')
    expect(tabStop(visible, null)).toBe('a1x-ii')
    // The open batch out of sight in its closed dataset: the dataset.
    const noCurrent = visibleNodes([
      leaf('z'),
      branch('a', false, [leaf('a-i', 'current')], 'chain')
    ])
    expect(tabStop(noCurrent, null)).toBe('a')
    expect(tabStop(visibleNodes([leaf('x'), leaf('y')]), null)).toBe('x')
    expect(tabStop([], 'x')).toBeNull()
  })
})
