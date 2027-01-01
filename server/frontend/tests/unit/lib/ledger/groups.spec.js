import { describe, expect, it } from 'vitest'

import {
  ENTRY_ABSENT,
  ENTRY_GAP,
  ENTRY_MEMBER,
  batchGroupSets,
  groupFor,
  groupSections,
  groupsByMember,
  groupsOf,
  lensColumnLabel,
  lensEntries,
  lensTitle,
  localChannelGroup,
  memberLabel,
  readsOtherwise,
  sampleGroupSets,
  stepFormula,
  stepLabel
} from '@/lib/ledger/groups.js'

import {
  BATCH_GROUPS,
  BATCH_PEAKS,
  CHANNEL_GROUP,
  CO_VARIATION_GROUP,
  HALOGEN_GROUP,
  SERIES_GROUP,
  TWIN_GROUP,
  idOf,
  member
} from './groupBatch.js'

const byId = new Map(BATCH_PEAKS.map((row) => [row.batch_peak_id, row]))
const rowOf = (m) => byId.get(m.batch_peak_id) ?? null
const shape = (entries) => entries.map((entry) => [entry.entry, entry.label, entry.formula])

describe('groups: a series', () => {
  // An assigned root, a proposed step either side, an assigned step up, and
  // no batch peak two steps up.
  const entries = lensEntries(SERIES_GROUP, rowOf)

  it('orders the steps from the lightest and puts a gap where no batch peak stands', () => {
    expect(shape(entries)).toEqual([
      [ENTRY_MEMBER, '−1 CH2', 'C4H6O4'],
      [ENTRY_MEMBER, 'root', 'C5H8O4'],
      [ENTRY_MEMBER, '+1 CH2', 'C6H10O4'],
      [ENTRY_GAP, '+2 CH2', 'C7H12O4'],
      [ENTRY_MEMBER, '+3 CH2', 'C8H14O4']
    ])
    // Each member is the ledger's own row, its tier with it.
    expect(
      entries.filter((e) => e.row).map((e) => [e.row.batch_peak_id, e.row.consensus_tier])
    ).toEqual([
      [idOf('down'), 'candidate'],
      [idOf('root'), 'assigned'],
      [idOf('up'), 'assigned'],
      [idOf('three'), 'candidate']
    ])
  })

  it('names the group and counts the gap apart from the batch peaks', () => {
    expect(lensTitle(SERIES_GROUP, entries)).toBe(
      'CH2 series from C5H8O4, through [M+NO3]-, 4 batch peaks, one step with no peak'
    )
    expect(lensColumnLabel(SERIES_GROUP)).toBe('Step')
  })

  it("draws the root's step as a gap where the root is no batch peak", () => {
    const rootless = { ...SERIES_GROUP, members: SERIES_GROUP.members.filter((m) => m.step) }
    expect(shape(lensEntries(rootless, rowOf)).map(([entry, label]) => [entry, label])).toEqual([
      [ENTRY_MEMBER, '−1 CH2'],
      [ENTRY_GAP, 'root'],
      [ENTRY_MEMBER, '+1 CH2'],
      [ENTRY_GAP, '+2 CH2'],
      [ENTRY_MEMBER, '+3 CH2']
    ])
  })

  it('reaches back to the root where every batch peak stands above it', () => {
    const above = { ...SERIES_GROUP, members: [member('three', { step: 3 })] }
    expect(lensEntries(above, rowOf).map((e) => [e.entry, e.label])).toEqual([
      [ENTRY_GAP, 'root'],
      [ENTRY_GAP, '+1 CH2'],
      [ENTRY_GAP, '+2 CH2'],
      [ENTRY_MEMBER, '+3 CH2']
    ])
  })

  it('lists a member the ledger has no row for as absent, apart from a gap', () => {
    // A sample that holds the root and the step up alone.
    const held = new Set([idOf('root'), idOf('up')])
    const sample = lensEntries(SERIES_GROUP, (m) => (held.has(m.batch_peak_id) ? rowOf(m) : null))
    expect(sample.map((e) => e.entry)).toEqual([
      ENTRY_ABSENT,
      ENTRY_MEMBER,
      ENTRY_MEMBER,
      ENTRY_GAP,
      ENTRY_ABSENT
    ])
    expect(lensTitle(SERIES_GROUP, sample, { scope: 'sample' })).toBe(
      'CH2 series from C5H8O4, through [M+NO3]-, 4 batch peaks, one step with no peak, ' +
        '2 not in this sample'
    )
  })

  it('writes a step formula, and none below zero', () => {
    expect(stepFormula('C5H8O4', 'CH2', 2)).toBe('C7H12O4')
    expect(stepFormula('C5H8O4', 'CH2', -1)).toBe('C4H6O4')
    expect(stepFormula('CH4', 'CH2', -3)).toBeNull()
    expect(stepFormula('C5H8O4', 'O', 1)).toBe('C5H8O5')
    expect(stepLabel(-2, 'O')).toBe('−2 O')
  })
})

describe('groups: two channels of one neutral in the batch scope', () => {
  const entries = lensEntries(CHANNEL_GROUP, rowOf)

  it("lists the channels in the server's order, each labelled by its ion", () => {
    expect(entries.map((e) => [e.row.batch_peak_id, e.label])).toEqual([
      [idOf('up_other'), '[M-H]-'],
      [idOf('up'), '[M+NO3]-']
    ])
    expect(lensTitle(CHANNEL_GROUP, entries)).toBe('C6H10O4 through two channels, 2 batch peaks')
    expect(lensColumnLabel(CHANNEL_GROUP)).toBe('Channel')
  })

  it('counts the channels a row is seen through', () => {
    expect(groupFor(BATCH_GROUPS, idOf('up'), 'channels')?.members).toHaveLength(2)
    // An isotope line is no channel of its family.
    expect(groupFor(BATCH_GROUPS, idOf('up_line'), 'channels')).toBeNull()
  })
})

describe('groups: a co-variation pair', () => {
  it('lists the record and its partner', () => {
    const entries = lensEntries(CO_VARIATION_GROUP, rowOf)
    expect(entries.map((e) => [e.row.batch_peak_id, e.label])).toEqual([
      [idOf('up_other'), '[M-H]-'],
      [idOf('up'), '[M+NO3]-']
    ])
    expect(lensTitle(CO_VARIATION_GROUP, entries)).toBe('Co-variation of C6H10O4, 2 batch peaks')
  })
})

describe('groups: a 14N twin', () => {
  it('names the twin by what the check calls it', () => {
    const entries = lensEntries(TWIN_GROUP, rowOf)
    expect(entries.map((e) => [e.row.batch_peak_id, e.label])).toEqual([
      [idOf('root'), '[M+NO3]-'],
      [idOf('twin'), '14N twin']
    ])
    expect(lensTitle(TWIN_GROUP, entries)).toBe('C5H8O4 and its 14N twin, 2 batch peaks')
  })

  it('opens the check pair the badge is about from the row of either side', () => {
    expect(groupFor(BATCH_GROUPS, idOf('twin'), 'check_pair')).toBe(TWIN_GROUP)
    // The root states two checks; its badge opens the first.
    expect(groupsOf(BATCH_GROUPS, idOf('root'), 'check_pair')).toHaveLength(2)
  })
})

describe('groups: a row in two series', () => {
  // The step up also stands on an O lattice from C6H10O3.
  const OXYGEN = {
    group_id: `series:bp-o:O:mech`,
    kind: 'series',
    unit: 'O',
    ionization_mechanism_id: 'mech',
    root_batch_peak_id: 'bp-o',
    root_formula: 'C6H10O3',
    members: [member('up', { step: 1 })]
  }
  const groups = [SERIES_GROUP, OXYGEN, CHANNEL_GROUP]

  it('is a member of both, and its badge opens the series its own record names', () => {
    expect(groupsOf(groups, idOf('up'), 'series').map((g) => g.unit)).toEqual(['CH2', 'O'])
    expect(groupFor(groups, idOf('up'), 'series', { unit: 'O' })).toBe(OXYGEN)
    expect(groupFor(groups, idOf('up'), 'series', { unit: 'CH2' })).toBe(SERIES_GROUP)
    expect(groupsByMember(groups).get(idOf('up'))).toEqual([SERIES_GROUP, OXYGEN, CHANNEL_GROUP])
  })

  it('is listed once by Group by series, and named again under the other', () => {
    const rows = BATCH_PEAKS.filter((row) => !row.isotopologue_of)
    const sections = groupSections(
      rows,
      batchGroupSets(groups, 'series'),
      (row) => row.batch_peak_id
    )
    expect(
      sections.map((s) => [s.name, s.rows.map((r) => r.batch_peak_id), s.references.length])
    ).toEqual([
      [
        'CH2 series from C5H8O4, through [M+NO3]-',
        [idOf('down'), idOf('root'), idOf('up'), idOf('three')],
        0
      ],
      ['O series from C6H10O3, through [M+NO3]-', [], 1],
      ['Ungrouped', [idOf('up_other'), idOf('two_other'), idOf('twin')], 0]
    ])
    expect(sections[1].references[0].under).toBe('CH2 series from C5H8O4, through [M+NO3]-')
  })
})

describe('groups: Group by', () => {
  it('by compound draws the channel groups and leaves the rest ungrouped', () => {
    const rows = BATCH_PEAKS.filter((row) => !row.isotopologue_of)
    const sections = groupSections(
      rows,
      batchGroupSets(BATCH_GROUPS, 'compound'),
      (r) => r.batch_peak_id
    )
    expect(sections.map((s) => [s.name, s.size, s.rows.length])).toEqual([
      ['C6H10O4', 2, 2],
      ['Ungrouped', 5, 5]
    ])
  })

  it('orders the sections by where their first row lands in the sort', () => {
    const rows = [...BATCH_PEAKS].filter((r) => !r.isotopologue_of).sort((a, b) => b.mz - a.mz)
    const sections = groupSections(
      rows,
      batchGroupSets(BATCH_GROUPS, 'series'),
      (r) => r.batch_peak_id
    )
    expect(sections[0].rows.map((r) => r.mz)).toEqual([236, 208, 194, 180])
  })

  it("puts first the section whose row the sort puts first, whatever the read's order", () => {
    const sets = [
      { key: 'a', name: 'A', ids: ['bp-root', 'bp-down'] },
      { key: 'b', name: 'B', ids: ['bp-three', 'bp-up'] }
    ]
    const rows = [...BATCH_PEAKS].filter((r) => !r.isotopologue_of).sort((a, b) => b.mz - a.mz)
    expect(groupSections(rows, sets, (r) => r.batch_peak_id).map((s) => s.name)).toEqual([
      'B',
      'A',
      'Ungrouped'
    ])
  })

  it('draws no section the filters leave empty, and the rows they keep Ungrouped', () => {
    // The filters keep only the twin, which is in no series: no series section
    // is drawn, and the twin is not dropped with them.
    const rows = BATCH_PEAKS.filter((row) => row.batch_peak_id === idOf('twin'))
    const sections = groupSections(
      rows,
      batchGroupSets(BATCH_GROUPS, 'series'),
      (r) => r.batch_peak_id
    )
    expect(sections.map((s) => [s.name, s.rows.map((r) => r.batch_peak_id)])).toEqual([
      ['Ungrouped', [idOf('twin')]]
    ])
    expect(sections[0].ungrouped).toBe(true)
  })

  it('draws nothing where the filters keep no row', () => {
    expect(
      groupSections([], batchGroupSets(BATCH_GROUPS, 'series'), (r) => r.batch_peak_id)
    ).toEqual([])
  })

  it("by compound in the sample scope groups the sample's own rows by neutral", () => {
    const rows = [
      { sample_peak_id: 'p1', assigned_formula: 'C6H10O4' },
      { sample_peak_id: 'p2', assigned_formula: 'C6H10O4' },
      { sample_peak_id: 'p3', assigned_formula: 'C5H8O4' }
    ]
    const sets = sampleGroupSets(
      rows,
      (r) => r.assigned_formula,
      (r) => r.sample_peak_id
    )
    expect(sets).toEqual([{ key: 'compound:C6H10O4', name: 'C6H10O4', ids: ['p1', 'p2'] }])
  })
})

describe("groups: a sample's own channels", () => {
  it('stand in for the batch where it serves none', () => {
    const rows = [
      { sample_peak_id: 'p2', sample_peak_mz: 208, assigned_formula: 'C6H10O4', tier: 'assigned' },
      { sample_peak_id: 'p1', sample_peak_mz: 145, assigned_formula: 'C6H10O4', tier: 'candidate' }
    ]
    const group = localChannelGroup(rows, {
      mechanismOf: (r) => (r.sample_peak_id === 'p1' ? '[M-H]-' : '[M+NO3]-')
    })
    expect(group.local).toBe(true)
    expect(group.members.map((m) => [m.sample_peak_id, m.mechanism])).toEqual([
      ['p1', '[M-H]-'],
      ['p2', '[M+NO3]-']
    ])
    const entries = lensEntries(group, (m) =>
      rows.find((r) => r.sample_peak_id === m.sample_peak_id)
    )
    expect(lensTitle(group, entries, { scope: 'sample' })).toBe(
      'C6H10O4 through two channels, 2 rows of this sample'
    )
    expect(localChannelGroup(rows.slice(0, 1))).toBeNull()
  })

  it('says nothing of a row no reading is asked of, nor of a gap', () => {
    expect(lensEntries(SERIES_GROUP, rowOf).map((entry) => entry.differs)).toEqual(
      lensEntries(SERIES_GROUP, rowOf).map(() => null)
    )
  })

  it('labels a member by its formula where it names no channel', () => {
    expect(memberLabel({ formula: 'C3H4O4' }, CHANNEL_GROUP)).toBe('C3H4O4')
  })
})

// A row on a member's peak that reads it otherwise than the group (MAS-1478).
describe('a row that differs from its member', () => {
  const LISTED = member('up') // C6H10O4 through [M+NO3]-, as C6H10NO7-
  const SAME = {
    formula: 'C6H10O4',
    ion_formula: 'C6H10NO7-',
    mechanism: '[M+NO3]-'
  }
  // A halogen lock's line, and a row of the same formula and channel.
  const ISO_MEMBER = { formula: 'C6H5BrO', ion_formula: 'C6H4[81Br]O-', mechanism: '[M-H]-' }
  const ISO_ROW = { formula: 'C6H5BrO', ion_formula: 'C6H4BrO-', mechanism: '[M-H]-' }

  it.each([
    ['the same reading', LISTED, SAME, false],
    ['its elements in another order', LISTED, { ...SAME, formula: 'C6O4H10' }, false],
    ['another formula', LISTED, { ...SAME, formula: 'C7H14O3' }, true],
    ['another mechanism of the formula', LISTED, { ...SAME, mechanism: '[M-H]-' }, true],
    ['one mechanism, the ion spelt otherwise', LISTED, { ...SAME, ion_formula: 'x' }, false],
    ['no mechanism, the same ion', LISTED, { ...SAME, mechanism: null }, false],
    [
      'no mechanism, the ion in another order',
      LISTED,
      { formula: 'C6H10O4', ion_formula: 'C6H10O7N-' },
      false
    ],
    ['no mechanism, another ion', LISTED, { formula: 'C6H10O4', ion_formula: 'C6H9O4-' }, true],
    [
      'no mechanism, another charge',
      LISTED,
      { formula: 'C6H10O4', ion_formula: 'C6H10NO7+' },
      true
    ],
    ['the formula alone', LISTED, { formula: 'C6H10O4' }, false],
    ['a bare ion', LISTED, { formula: null, ion_formula: 'C6H10NO7-' }, true],
    ['nothing', LISTED, { formula: null, ion_formula: null }, true],
    ['a member with no reading', { batch_peak_id: 'bp-x' }, SAME, false],
    [
      'a bare-ion member, the same ion',
      { ion_formula: 'C6H10NO7-' },
      { ion_formula: 'C6H10NO7-' },
      false
    ],
    ['neither side with a reading', { batch_peak_id: 'bp-x' }, {}, false],
    ['a bare-ion member, the same ion of a formula', { ion_formula: 'C6H10NO7-' }, SAME, false],
    ['a bare-ion member, now nothing', { ion_formula: 'C6H10NO7-' }, {}, true],
    // A row that says whether it is an isotope peak (MAS-1497): the sample's.
    ['an isotope peak of the same reading', LISTED, { ...SAME, isotope: '[13C]' }, true],
    ['the same reading, said to be no isotope peak', LISTED, { ...SAME, isotope: null }, false],
    [
      'an isotope peak of another formula',
      LISTED,
      { ...SAME, formula: 'C7H14O3', isotope: '[13C]' },
      true
    ],
    ['a line member, the row no isotope peak', ISO_MEMBER, { ...ISO_ROW, isotope: null }, true],
    ['a line member, the row a line too', ISO_MEMBER, { ...ISO_ROW, isotope: '[81Br]' }, false],
    // The batch's rows are the members' own batch peaks, and do not say.
    ['a line member, a row that does not say', ISO_MEMBER, ISO_ROW, false]
  ])('%s', (_, listed, reading, differs) => {
    expect(readsOtherwise(listed, reading, CHANNEL_GROUP)).toBe(differs)
  })

  // A member that shows no isotope is no line only in a group that holds none
  // (channels, series). A halogen lock's or a co-variation's may be a line
  // whose ion formula is its M0's, which says nothing of it.
  const BARE_LINE = { ...ISO_MEMBER, ion_formula: 'C6H4BrO-' }
  it.each([
    ['a channel', CHANNEL_GROUP, { ...SAME, isotope: '[13C]' }, true],
    ['a series', SERIES_GROUP, { ...SAME, isotope: '[13C]' }, true],
    ['a halogen lock, the row a line', HALOGEN_GROUP, { ...ISO_ROW, isotope: '[81Br]' }, false],
    ['a halogen lock, the row no line', HALOGEN_GROUP, { ...ISO_ROW, isotope: null }, false],
    ['a co-variation, the row a line', CO_VARIATION_GROUP, { ...SAME, isotope: '[13C]' }, false],
    ['no group', null, { ...SAME, isotope: '[13C]' }, false]
  ])('a member with no bracket in %s', (_, group, reading, differs) => {
    const listed = group === HALOGEN_GROUP ? BARE_LINE : LISTED
    expect(readsOtherwise(listed, reading, group)).toBe(differs)
  })

  it("lists a halogen lock's bracketless line as the sample's line, no difference", () => {
    const lock = {
      ...HALOGEN_GROUP,
      members: [
        { ...member('root'), formula: 'C6H5BrO', ion_formula: 'C6H4BrO-', mechanism: '[M-H]-' },
        { ...member('root_line'), ...BARE_LINE }
      ]
    }
    const entries = lensEntries(lock, rowOf, {
      scope: 'sample',
      current: true,
      readingOf: (row) => ({
        ...ISO_ROW,
        isotope: row.batch_peak_id === idOf('root_line') ? '[81Br]' : null
      })
    })
    expect(entries.map((entry) => [entry.entry, entry.differs])).toEqual([
      ['member', null],
      ['member', null]
    ])
    expect(lensTitle(lock, entries, { scope: 'sample', current: true })).not.toContain('differs')
  })

  const entriesOf = (
    reading,
    { group = CHANNEL_GROUP, scope = 'sample', current = scope === 'sample' } = {}
  ) =>
    lensEntries(group, rowOf, {
      scope,
      current,
      readingOf: (row) =>
        row.batch_peak_id === idOf('up')
          ? reading
          : { formula: 'C6H10O4', ion_formula: 'C6H9O4-', mechanism: '[M-H]-' }
    })
  const differsOf = (...args) => entriesOf(...args).map((entry) => entry.differs)

  it('keeps the row at its place, under its label, and says what the batch reads', () => {
    const entries = entriesOf({ formula: 'C7H14O3', mechanism: '[M-H]-' })
    expect(entries.map((e) => [e.entry, e.label])).toEqual([
      ['member', '[M-H]-'],
      ['member', '[M+NO3]-']
    ])
    expect(entries.map((e) => e.differs)).toEqual([
      null,
      {
        note: 'differs: batch reads C6H10O4',
        tooltip:
          'The batch assigns this peak as C6H10O4 through [M+NO3]-, so the group lists it. ' +
          "This sample's row assigns it as C7H14O3 through [M-H]-"
      }
    ])
  })

  it('names the channel where the formula is the same', () => {
    expect(differsOf({ formula: 'C6H10O4', mechanism: '[M-H]-' })[1]).toEqual({
      note: 'differs: batch reads [M+NO3]-',
      tooltip:
        'The batch assigns this peak as C6H10O4 through [M+NO3]-, so the group lists it. ' +
        "This sample's row assigns it as C6H10O4 through [M-H]-"
    })
  })

  // A sample that reads the member's peak as a line of another row's isotope
  // pattern (MAS-1497).
  describe('an isotope peak on one side only', () => {
    it('names the isotope peak apart where the formula is the same', () => {
      expect(differsOf({ ...SAME, isotope: '[13C]' })[1]).toEqual({
        note: 'differs: batch reads C6H10O4, not an isotope peak',
        tooltip:
          'The batch assigns this peak as C6H10O4 through [M+NO3]-, so the group lists it. ' +
          "This sample's row assigns it as the [13C] isotope peak of C6H10O4 through [M+NO3]-"
      })
      expect(differsOf({ ...SAME, isotope: '[13C]' }, { current: false })[1].note).toBe(
        'differs: listed as C6H10O4, not an isotope peak'
      )
    })

    it('names the formula where it is another', () => {
      expect(differsOf({ ...SAME, formula: 'C7H14O3', isotope: '[13C]' })[1]).toEqual({
        note: 'differs: batch reads C6H10O4',
        tooltip:
          'The batch assigns this peak as C6H10O4 through [M+NO3]-, so the group lists it. ' +
          "This sample's row assigns it as the [13C] isotope peak of C7H14O3 through [M+NO3]-"
      })
    })

    it("names the member's isotope where it is the line and the row is not", () => {
      const group = { ...CHANNEL_GROUP, members: [{ ...LISTED, ...ISO_MEMBER }] }
      const [differs] = lensEntries(group, rowOf, {
        scope: 'sample',
        current: true,
        readingOf: () => ({ ...ISO_ROW, isotope: null })
      }).map((entry) => entry.differs)
      expect(differs.note).toBe('differs: batch reads the [81Br] isotope peak of C6H5BrO')
    })

    it('counts it in the bar as a row that differs, not as one the sample lacks', () => {
      const entries = entriesOf({ ...SAME, isotope: '[13C]' })
      expect(entries.map((entry) => entry.entry)).toEqual(['member', 'member'])
      expect(lensTitle(CHANNEL_GROUP, entries, { scope: 'sample', current: true })).toBe(
        'C6H10O4 through two channels, 2 batch peaks, 1 differs in this sample'
      )
    })
  })

  it('says so of a row with no formula, and of one that is a bare ion', () => {
    expect(differsOf({})[1].tooltip).toContain("This sample's row gives it no formula")
    expect(differsOf({ ion_formula: 'C6H10NO7-' })[1].tooltip).toContain(
      "This sample's row assigns it as C6H10NO7-"
    )
  })

  it('names the ion of a member that is a bare ion', () => {
    const bare = { ...member('up'), formula: null, mechanism: null }
    const group = { ...CHANNEL_GROUP, members: [member('up_other'), bare] }
    expect(
      differsOf({ formula: 'C7H14O3', mechanism: '[M-H]-', ion_formula: 'x' }, { group })[1]
    ).toEqual({
      note: 'differs: batch reads C6H10NO7-',
      tooltip:
        'The batch assigns this peak as C6H10NO7-, so the group lists it. ' +
        "This sample's row assigns it as C7H14O3 through [M-H]-"
    })
  })

  it("calls neither reading the newer, in the batch's ledger and over a sample's own rows", () => {
    const apart = {
      note: 'differs: listed as C6H10O4',
      tooltip:
        'The group lists this peak as C6H10O4 through [M+NO3]-. ' +
        'The row shown assigns it as C7H14O3, as the ion C7H13O3-'
    }
    const row = { formula: 'C7H14O3', ion_formula: 'C7H13O3-' }
    expect(differsOf(row, { scope: 'batch' })[1]).toEqual(apart)
    expect(differsOf(row, { scope: 'batch', current: true })[1]).toEqual(apart)
    expect(differsOf(row, { group: { ...CHANNEL_GROUP, local: true } })[1]).toEqual(apart)
    expect(differsOf({}, { scope: 'batch' })[1].tooltip).toContain(
      'The row shown gives it no formula'
    )
  })

  it("says what the batch read, of a sample's group not read with the rows shown", () => {
    expect(differsOf({ formula: 'C7H14O3' }, { current: false })[1]).toEqual({
      note: 'differs: listed as C6H10O4',
      tooltip:
        'The batch assigned this peak as C6H10O4 through [M+NO3]- when the group was last loaded. ' +
        'The row shown assigns it as C7H14O3'
    })
  })

  it('names the isotope of a row that is an isotope line, beside an ion too', () => {
    const text = (reading) => differsOf({ isotope: '[13C]', ...reading })[1].tooltip
    expect(text({ formula: 'C7H14O3', mechanism: '[M-H]-' })).toContain(
      'assigns it as the [13C] isotope peak of C7H14O3 through [M-H]-'
    )
    expect(text({ ion_formula: 'C7H13O3-' })).toContain(
      'assigns it as the [13C] isotope peak of C7H13O3-'
    )
    expect(text({})).toContain("This sample's row gives it no formula")
  })

  describe('names the isotope of a member that is an isotope line', () => {
    const listed = (member, options) =>
      differsOf(
        { formula: 'C7H14O3', mechanism: '[M-H]-', ion_formula: 'C7H13O3-' },
        { group: { ...CHANNEL_GROUP, members: [{ ...LISTED, ...member }] }, ...options }
      )[0]
    const LINE = { formula: 'C6H5BrO', ion_formula: 'C6H4[81Br]O-', mechanism: '[M-H]-' }

    it('in the note and the hover, read now or before', () => {
      expect(listed(LINE)).toEqual({
        note: 'differs: batch reads the [81Br] isotope peak of C6H5BrO',
        tooltip:
          'The batch assigns this peak as the [81Br] isotope peak of C6H5BrO through [M-H]-, so the ' +
          "group lists it. This sample's row assigns it as C7H14O3 through [M-H]-"
      })
      expect(listed(LINE, { scope: 'batch' })).toEqual({
        note: 'differs: listed as the [81Br] isotope peak of C6H5BrO',
        tooltip:
          'The group lists this peak as the [81Br] isotope peak of C6H5BrO through [M-H]-. ' +
          'The row shown assigns it as C7H14O3 through [M-H]-'
      })
    })

    // A labelled reagent's atom is part of every line of its ion, spelled with
    // a caret or in brackets: it is no isotope of the line.
    it.each([
      ['two isotopes', { ion_formula: '[13C]C5H4[81Br]O-' }, 'the [13C][81Br] isotope peak of '],
      ['no bracket', { ion_formula: 'C6H4BrO-' }, ''],
      ['no ion formula', { ion_formula: null }, ''],
      ['a line, no mechanism', { mechanism: null }, 'the [81Br] isotope peak of '],
      [
        "a labelled reagent's line",
        { mechanism: '[M+^NO3]-', ion_formula: '[13C]C5H5BrO4^N-' },
        'the [13C] isotope peak of '
      ],
      [
        "a labelled reagent's main peak in brackets",
        { mechanism: '[M+^NO3]-', ion_formula: '[15N]C6H5BrO4-' },
        ''
      ],
      [
        "a labelled formula's main peak in brackets",
        { formula: 'H^NO3', ion_formula: '[15N]O3-' },
        ''
      ],
      [
        'the unlabelled remainder, which has no bracket',
        { mechanism: '[M+^NO3]-', ion_formula: 'C6H5BrNO4-' },
        ''
      ]
    ])('%s', (_, edit, line) => {
      const member = { ...LINE, ...edit }
      const { note, tooltip } = listed(member)
      expect(note).toBe(`differs: batch reads ${line}${member.formula}`)
      expect(tooltip).toContain(`The batch assigns this peak as ${line}${member.formula}`)
    })

    it('but not of a bare ion, which shows it', () => {
      const { note, tooltip } = listed({ ...LINE, formula: null, mechanism: null })
      expect(note).toBe('differs: batch reads C6H4[81Br]O-')
      expect(tooltip).toContain('The batch assigns this peak as C6H4[81Br]O-, so')
    })
  })

  it('counts the rows that differ apart in the bar', () => {
    const other = { formula: 'C7H14O3', mechanism: '[M-H]-' }
    const title = (group, entries, scope, current = scope === 'sample') =>
      lensTitle(group, entries, { scope, current })
    expect(title(CHANNEL_GROUP, entriesOf(other), 'sample')).toBe(
      'C6H10O4 through two channels, 2 batch peaks, 1 differs in this sample'
    )
    const both = lensEntries(CHANNEL_GROUP, rowOf, { readingOf: () => ({}), scope: 'sample' })
    expect(title(CHANNEL_GROUP, both, 'sample')).toBe(
      'C6H10O4 through two channels, 2 batch peaks, 2 differ in this sample'
    )
    expect(title(CHANNEL_GROUP, entriesOf(other, { scope: 'batch' }), 'batch')).toBe(
      'C6H10O4 through two channels, 2 batch peaks, 1 differs from the group'
    )
    const local = { ...CHANNEL_GROUP, local: true }
    expect(title(local, entriesOf(other, { group: local }), 'sample')).toBe(
      'C6H10O4 through two channels, 2 rows of this sample, 1 differs from the group'
    )
    expect(title(CHANNEL_GROUP, both, 'sample', false)).toBe(
      'C6H10O4 through two channels, 2 batch peaks, 2 differ from the group'
    )
  })
})
