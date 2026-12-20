import { describe, it, expect } from 'vitest'

import {
  acrossReadings,
  agreementLine,
  batchDecisions,
  batchMembers,
  batchWhyNotes,
  enginesLine,
  holdingMarks,
  memberName,
  otherReadings,
  samplesStrip,
  unsettledSplit
} from '@/lib/panes/PanePeakAssign/card/batchReadings.js'

const ROW = {
  consensus_formula: 'A1',
  consensus_ion_formula: 'A1-',
  n_assigned: 4,
  n_winner: 2
}
const member = (id, formula, extra = {}) => ({
  sample_item_id: id,
  intensity: 1,
  tier: 'assigned',
  role: null,
  formula,
  assigned: Boolean(formula),
  unstated: null,
  ...extra
})

describe('enginesLine', () => {
  it('counts the samples another engine read, out of those that hold the peak', () => {
    expect(enginesLine({ mascope: 7, peaky: 3 }, 10)).toBe('3 of 10 samples read by peaky')
    expect(enginesLine({ peaky: 1 }, 1)).toBe('1 of 1 sample read by peaky')
    // Out of every sample that holds it, those whose member names no engine
    // included.
    expect(enginesLine({ mascope: 2, peaky: 1 }, 5)).toBe('1 of 5 samples read by peaky')
  })

  it('names the larger of two other engines first', () => {
    expect(enginesLine({ mascope: 5, alpha: 2, beta: 3 }, 10)).toBe(
      '3 of 10 samples read by beta, 2 by alpha'
    )
    // A tie reads in name order.
    expect(enginesLine({ beta: 2, alpha: 2 }, 4)).toBe('2 of 4 samples read by alpha, 2 by beta')
  })

  it("says nothing where only this deployment's engines read the peak", () => {
    expect(enginesLine({ mascope: 10 }, 10)).toBe('')
    // The reserved names, as the server reserves them: case-insensitively.
    expect(enginesLine({ Mascope: 2, 'mascope-copy': 1, batch: 1 }, 4)).toBe('')
    expect(enginesLine({ peaky: 0 }, 4)).toBe('')
    // A row from a server that predates the count, or whose members predate it.
    expect(enginesLine(null, 4)).toBe('')
    expect(enginesLine(undefined, 4)).toBe('')
  })

  it('counts out of the members that name an engine where the samples are unknown', () => {
    expect(enginesLine({ mascope: 2, peaky: 1 })).toBe('1 of 3 samples read by peaky')
  })
})

describe('agreementLine', () => {
  it('names the total only where it covers the samples that hold the peak', () => {
    const batch = { formula: 'A1', present: 3, assigned: 2, winners: 1 }
    expect(agreementLine(batch, 5)).toBe('in 3 of 5 samples, 1 of the 2 with a formula agrees')
    expect(agreementLine(batch, 2)).toMatch(/^in 3 samples,/)
    expect(agreementLine(batch)).toMatch(/^in 3 samples,/)
  })

  it('says of one sample only where it is', () => {
    expect(agreementLine({ formula: 'A1', present: 1, assigned: 1, winners: 1 }, 1)).toBe(
      'in 1 of 1 sample'
    )
  })
})

describe('batchMembers', () => {
  const series = (ids, intensities, tiers = []) => ({
    peak_series: { sample_item_ids: ids, intensities, tiers }
  })
  const run = { peak_assignment_id: 'pa', tier: 'candidate', role: 'M0', unstated: 'no_formula' }

  it('lists them brightest first, one with no intensity last', () => {
    const ids = batchMembers(series(['a', 'b', 'c'], [1, null, 3]), null, ROW).map(
      (m) => m.sample_item_id
    )
    expect(ids).toEqual(['c', 'a', 'b'])
  })

  // The vote reads the member, which a batch stage can rewrite and leave its
  // run row as the run wrote it.
  it("keeps the member's own tier, and no vote of a run row the batch passed by", () => {
    const readings = [
      { ...run, sample_item_id: 'a', assigned_formula: 'B2', member_stage: 'series' },
      {
        ...run,
        sample_item_id: 'b',
        assigned_formula: 'A1',
        member_stage: 'known_species',
        batch_stage: 'known_species'
      },
      { ...run, sample_item_id: 'c', assigned_formula: 'A1' },
      { sample_item_id: 'd', peak_assignment_id: null, member_stage: 'search', unstated: null }
    ]
    const members = batchMembers(
      series(['a', 'b', 'c', 'd'], [4, 3, 2, 1], Array(4).fill('assigned')),
      readings,
      ROW
    )
    expect(members.map((m) => m.tier)).toEqual(Array(4).fill('assigned'))
    expect(members.map((m) => m.formula)).toEqual([null, 'A1', 'A1', 'A1'])
    expect(members.map((m) => m.runFormula)).toEqual(['B2', null, null, null])
  })

  // Marks nest: the series stage can take a member a listed claim rewrote, and
  // leave the row reading the claim.
  it('knows no vote of a row one stage rewrote under another', () => {
    const readings = [
      {
        ...run,
        sample_item_id: 'a',
        assigned_formula: 'LISTED',
        member_stage: 'series',
        batch_stage: 'known_species'
      },
      { ...run, sample_item_id: 'b', assigned_formula: 'B2' }
    ]
    const members = batchMembers(series(['a', 'b'], [2, 1]), readings, ROW)
    expect(members[0]).toMatchObject({ formula: null, runFormula: null, role: null })
    expect(otherReadings(ROW, members)).toEqual([{ formula: 'B2', count: 1 }])
  })

  describe("a rewritten member's role", () => {
    const REAGENT = {
      consensus_formula: null,
      consensus_ion_formula: 'S-',
      consensus_role: 'reagent'
    }
    const roleOf = (reading, tier = 'unassigned', row = REAGENT) =>
      batchMembers(series(['a'], [1], [tier]), [{ sample_item_id: 'a', ...reading }], row)[0].role

    it("is the batch peak's, where a stage claimed it for the source and left its row alone", () => {
      const noRun = { peak_assignment_id: null, role: null }
      const imported = { ...run, role: 'M0', assigned_formula: 'B2' }
      for (const member_stage of ['water_ladders', 'known_species']) {
        expect(roleOf({ ...noRun, member_stage, batch_stage: null })).toBe('reagent')
        expect(roleOf({ ...imported, member_stage, batch_stage: null })).toBe('reagent')
      }
    })

    it("is never its row's", () => {
      const claimedRow = { ...run, role: 'reagent', batch_stage: null }
      expect(roleOf({ ...claimedRow, member_stage: 'series' }, 'assigned')).toBeNull()
      // Unassigned, by a stage that claims nothing.
      expect(roleOf({ ...claimedRow, member_stage: 'search' })).toBeNull()
      // A listed compound: a formula and a tier, so no source's claim.
      expect(roleOf({ ...claimedRow, member_stage: 'known_species' }, 'candidate')).toBeNull()
      // A batch peak no role accounts for.
      expect(roleOf({ ...claimedRow, member_stage: 'known_species' }, 'unassigned', ROW)).toBeNull()
    })

    it("is the row's where the stage rewrote both, or none did", () => {
      const claimedRow = { ...run, role: 'artifact' }
      const both = { member_stage: 'water_ladders', batch_stage: 'water_ladders' }
      expect(roleOf({ ...claimedRow, ...both })).toBe('artifact')
      expect(roleOf({ ...claimedRow, member_stage: null, batch_stage: null })).toBe('artifact')
    })
  })

  it('keeps what else the reads say of a member', () => {
    const readings = [{ ...run, sample_item_id: 'a', assigned_formula: 'B2', role: 'reagent' }]
    const record = series(['a'], [2])
    record.peak_series.sample_peak_ids = ['p1']
    expect(batchMembers(record, readings, ROW)[0]).toMatchObject({
      sample_peak_id: 'p1',
      role: 'reagent',
      assigned: true,
      unstated: 'no_formula'
    })
  })

  it('reads the consensus for a run-less member whose level of it is stated, else nothing', () => {
    const readings = [
      { sample_item_id: 'a', peak_assignment_id: null, unstated: null },
      { sample_item_id: 'b', peak_assignment_id: null, unstated: 'no_run' }
    ]
    const members = batchMembers(series(['a', 'b'], [2, 1]), readings, ROW)
    expect(members.map((m) => m.formula)).toEqual(['A1', null])
    // An earlier run keeps none.
    expect(batchMembers(series(['a'], [1]), null, ROW)[0].formula).toBeNull()
  })

  it('names a member by its ion under an ion consensus, and where a source claimed it', () => {
    const readings = [
      { ...run, sample_item_id: 'a', assigned_formula: 'B2', ion_formula: 'A1-' },
      { ...run, sample_item_id: 'b', assigned_formula: null, ion_formula: 'S-' }
    ]
    const ids = series(['a', 'b'], [2, 1])
    const byIon = { consensus_formula: null, consensus_ion_formula: 'A1-' }
    expect(batchMembers(ids, readings, byIon).map((m) => m.formula)).toEqual(['A1-', 'S-'])
    expect(batchMembers(ids, readings, ROW).map((m) => m.formula)).toEqual(['B2', 'S-'])
  })
})

describe("batchMembers, with each member's own reading served (MAS-1507)", () => {
  const series = (ids, intensities, tiers, roles) => ({
    peak_series: { sample_item_ids: ids, intensities, tiers, ...(roles && { roles }) }
  })
  const own = (id, member_formula, extra = {}) => ({
    sample_item_id: id,
    peak_assignment_id: 'pa',
    assigned_formula: 'A1',
    ion_formula: 'A1-',
    role: 'M0',
    member_formula,
    member_ion_formula: member_formula ? `${member_formula}-` : null,
    member_role: 'M0',
    pinned: false,
    unstated: null,
    member_stage: null,
    batch_stage: null,
    ...extra
  })

  it("shows a rewritten member's own formula, and its run's beside it", () => {
    const readings = [
      own('a', 'B2', { member_stage: 'series' }),
      own('b', 'A1'),
      // Its row rewritten in place by the batch: not its run's own.
      own('c', 'B2', { member_stage: 'series', batch_stage: 'known_species' })
    ]
    const members = batchMembers(series(['a', 'b', 'c'], [3, 2, 1]), readings, ROW)
    expect(members.map((m) => [m.formula, m.runFormula])).toEqual([
      ['B2', 'A1'],
      ['A1', null],
      ['B2', null]
    ])
    // The vote's counts read the member's own formula, not the row's.
    expect(otherReadings(ROW, members)).toEqual([{ formula: 'B2', count: 2 }])
  })

  it('reads a member with no run row, and a source claimed, by its own', () => {
    const readings = [
      own('a', 'A1', { peak_assignment_id: null, assigned_formula: null, unstated: 'no_run' }),
      own('b', null, {
        member_ion_formula: 'S-',
        member_role: 'reagent',
        member_stage: 'known_species'
      })
    ]
    const members = batchMembers(
      series(['a', 'b'], [2, 1], ['assigned', 'unassigned']),
      readings,
      ROW
    )
    expect(members.map((m) => [m.formula, m.role, m.assigned])).toEqual([
      ['A1', 'M0', true],
      ['S-', 'reagent', false]
    ])
    expect(memberName(members[1])).toBe('reagent')
  })

  it('names a member by its own ion under an ion consensus', () => {
    const byIon = { consensus_formula: null, consensus_ion_formula: 'B2-' }
    const [member] = batchMembers(series(['a'], [1]), [own('a', 'B2')], byIon)
    expect(member.formula).toBe('B2-')
    expect(member.runFormula).toBe('A1-')
  })

  it('says which members carry the pin', () => {
    const readings = [own('a', 'A1', { pinned: true }), own('b', 'B2')]
    const members = batchMembers(series(['a', 'b'], [2, 1]), readings, ROW)
    expect(members.map((m) => m.pinned)).toEqual([true, false])
  })

  it("takes each member's role from the series, and knows where it does not know it", () => {
    // An earlier run's snapshot: no member readings, a role per member.
    const members = batchMembers(
      series(
        ['a', 'b', 'c'],
        [3, 2, 1],
        ['unassigned', 'unassigned', 'assigned'],
        ['reagent', null, null]
      ),
      null,
      ROW
    )
    expect(members.map((m) => [m.role, m.roleKnown])).toEqual([
      ['reagent', true],
      [null, false],
      [null, false]
    ])
    // Unassigned with no role known could be a source's: not known, not unassigned.
    expect(members.map(memberName)).toEqual(['reagent', 'role not known', 'assigned'])
    // The series' role wins over what the row says.
    const [served] = batchMembers(
      series(['a'], [1], ['unassigned'], ['artifact']),
      [own('a', null, { role: 'M0', member_role: 'artifact' })],
      ROW
    )
    expect(served.role).toBe('artifact')
  })

  it("falls back to today's inference against a server without the keys", () => {
    const legacy = { sample_item_id: 'a', peak_assignment_id: 'pa', assigned_formula: 'B2' }
    const rewritten = { ...legacy, member_stage: 'series', batch_stage: null }
    const tiers = ['unassigned']
    const [plain] = batchMembers(series(['a'], [1], tiers), [legacy], ROW)
    const [inferred] = batchMembers(series(['a'], [1], tiers), [rewritten], ROW)
    expect([plain.formula, plain.runFormula, plain.pinned, plain.roleKnown]).toEqual([
      'B2',
      null,
      false,
      true
    ])
    expect([inferred.formula, inferred.runFormula]).toEqual([null, 'B2'])
    // No roles served: an unassigned member is said as unassigned, as before.
    expect(memberName(plain)).toBe('unassigned')
  })
})

describe('otherReadings', () => {
  it('counts what the others read, most read first', () => {
    const members = ['A1', 'B2', 'C3', 'C3', null].map((f, i) => member(`s${i}`, f))
    expect(otherReadings(ROW, members)).toEqual([
      { formula: 'C3', count: 2 },
      { formula: 'B2', count: 1 }
    ])
  })

  it('never contradicts the agreement the server counted', () => {
    const all = { ...ROW, n_winner: 4 }
    const claimed = member('b', 'S-', { assigned: false })
    expect(otherReadings(all, [member('a', 'B2'), claimed])).toEqual([{ formula: 'S-', count: 1 }])
  })
})

describe('unsettledSplit', () => {
  it('is null for a settled consensus, and names no pair it does not know', () => {
    expect(unsettledSplit(ROW, [member('a', 'B2')])).toBeNull()
    expect(unsettledSplit({ ...ROW, is_ambiguous: true }, [])).toEqual({
      formulas: null,
      text: "The batch's consensus is not settled"
    })
  })

  it('names no pair where the batch names no formula of its own', () => {
    const row = { consensus_formula: null, is_ambiguous: true }
    expect(unsettledSplit(row, [member('a', 'B2')]).formulas).toBeNull()
  })

  it("takes no source's ion for the second formula", () => {
    const pin = { ...ROW, is_ambiguous: true, curated: true, n_assigned: 0, n_winner: 0 }
    const claimed = ['a', 'b'].map((id) => member(id, 'S-', { assigned: false }))
    expect(unsettledSplit(pin, claimed)).toEqual({
      formulas: null,
      text: "The batch's consensus is not settled"
    })
    expect(unsettledSplit(pin, [...claimed, member('c', 'B2')])).toEqual({
      formulas: ['A1', 'B2'],
      text: 'Not settled between A1 and B2'
    })
  })
})

describe("unsettledSplit, with the vote's runners-up served (MAS-1507)", () => {
  const UNSETTLED = { ...ROW, is_ambiguous: true }
  // A few bright samples read B2, more dim ones C3.
  const members = [
    member('a', 'B2', { intensity: 900 }),
    member('b', 'C3', { intensity: 10 }),
    member('c', 'C3', { intensity: 12 }),
    member('d', 'C3', { intensity: 11 })
  ]
  const ranked = [
    { formula: 'B2', evidence_share: 0.3, n: 1 },
    { formula: 'C3', evidence_share: 0.2, n: 3 }
  ]

  it("names the vote's runner-up, not the formula most members read", () => {
    expect(unsettledSplit({ ...UNSETTLED, alternatives: ranked }, members)).toEqual({
      formulas: ['A1', 'B2'],
      text: 'Not settled between A1 and B2'
    })
    // Without the ranking, the one most members read, as before.
    expect(unsettledSplit(UNSETTLED, members).text).toBe('Not settled between A1 and C3')
    expect(unsettledSplit({ ...UNSETTLED, alternatives: null }, members).formulas).toEqual([
      'A1',
      'C3'
    ])
  })

  it('names no pair where the vote ranked none, whatever the members read', () => {
    expect(unsettledSplit({ ...UNSETTLED, alternatives: [] }, members)).toEqual({
      formulas: null,
      text: "The batch's consensus is not settled"
    })
  })
})

describe('samplesStrip', () => {
  const samples = [
    { sample_item_id: 'late', datetime: '2026-01-02T00:00:00' },
    { sample_item_id: 'undated' },
    { sample_item_id: 'early', datetime: '2026-01-01T00:00:00' }
  ]

  it('puts a sample with no time last, and keeps a sliver for no intensity', () => {
    const { slots } = samplesStrip(samples, [
      member('late', 'A1', { intensity: 10 }),
      member('early', 'A1', { intensity: null })
    ])
    expect(slots.map((slot) => slot.id)).toEqual(['early', 'late', 'undated'])
    expect(slots.map((slot) => slot.height)).toEqual([0.06, 1, 0])
    expect(slots[2].member).toBeNull()
  })

  it('names a tick of neither formula, and keeps the tiers where no reading is known', () => {
    const split = samplesStrip(samples, [member('late', 'A1'), member('early', null)], ['A1', 'B2'])
    expect(split.slots.map((slot) => slot.tone)).toEqual(['neither', 'first', null])
    expect(split.legend.map(({ label }) => label)).toEqual(['A1', 'neither, or not known'])

    const unknown = samplesStrip(samples, [member('late', null)], ['A1', 'B2'])
    expect(unknown.slots[1].tone).toBe('assigned')
  })

  it('colours a member a source claimed by its role', () => {
    const { slots, legend } = samplesStrip(samples, [member('late', 'S-', { role: 'reagent' })])
    expect(slots[1].tone).toBe('reagent')
    expect(legend).toEqual([{ tone: 'reagent', label: 'reagent' }])
  })
})

describe('batchWhyNotes', () => {
  it('tallies the tiers only where they are every vote for the consensus', () => {
    const members = [member('a', 'A1'), member('b', 'A1', { tier: 'candidate' })]
    expect(batchWhyNotes(ROW, members)[0]).toMatch(/: 1 assigned, 1 candidate\.$/)
    expect(batchWhyNotes({ ...ROW, n_winner: 3 }, members)[0]).toMatch(/intensity\.$/)
  })

  // The strip gives its members their parent's formula and tier, so the row
  // has the parent's consensus.
  it('says which isotope line a stripped batch peak was read as, and nothing else', () => {
    const notes = batchWhyNotes(
      {
        ...ROW,
        consensus_tier: 'assigned',
        line_owner_id: 'bp-0',
        n_winner: 4,
        merged_isotopologue_of: {
          batch_peak_id: 'bp-0',
          label: '13C',
          formula: 'A1',
          ratio: 0.11,
          spectra: 4,
          median_factor: 1.1,
          displaced: { formula: 'B2' }
        }
      },
      [member('a', 'A1')]
    )
    expect(notes).toHaveLength(1)
    expect(notes[0]).toContain('13C isotopologue of A1')
  })

  it('says a pin no sample reads is held, and one they read is their vote', () => {
    const pin = { ...ROW, curated: true }
    expect(batchWhyNotes({ ...pin, n_assigned: 2, n_winner: 0 }, [])[0]).toContain(
      'no sample is assigned it'
    )
    // Nothing is pinned where the server counts no votes.
    expect(batchWhyNotes({ ...ROW, n_winner: null }, [])[0]).toMatch(/^The tier comes from a vote/)
    const [note] = batchWhyNotes({ ...pin, n_winner: 1 }, [member('a', 'A1')])
    expect(note).toBe(
      'The tier comes from a vote of the samples assigned A1, weighted by fit and intensity: 1 assigned.'
    )
  })

  it("says a source's claims outnumber the readings, whoever made them", () => {
    const most =
      'Most samples with an assignment for this peak have it as a source ion or a ' +
      'detector artifact, not as a compound.'
    for (const consensus_role of ['reagent', 'artifact']) {
      expect(batchWhyNotes({ consensus_formula: null, consensus_role }, [])).toEqual([most])
    }
    const row = {
      consensus_formula: null,
      consensus_role: 'reagent',
      water_ladder: { rung: { ion: 'Br-(H2O)2' }, passed_in: [0], partition_segments: 2 }
    }
    expect(batchWhyNotes(row, [])).toEqual([
      most,
      'What the batch decided: Br-(H2O)2: a water-ladder rung in 1 of 2 stretches of acquisition.'
    ])
  })

  it('says a search found no composition only where it found none', () => {
    const persistence = { n_present: 3, n_samples: 4, share: 0.75, formula: 'B2' }
    const notes = batchWhyNotes({ consensus_formula: null, persistence }, [])
    expect(notes.some((note) => note.includes('no composition'))).toBe(false)
  })

  it('says what else it knows of an unassigned one', () => {
    const notes = batchWhyNotes(
      {
        consensus_formula: null,
        persistence: { n_present: 3, n_samples: 4, share: 0.75 },
        stamped_isotopologue_of: { batch_peak_id: 'bp-0', label: '34S', holds: 1, judged: 1 }
      },
      [member('a', 'B2', { unstated: 'other_formula' })]
    )
    expect(notes).toEqual([
      'No sample has a formula for this peak that the batch can count.',
      "1 sample's run assigns a formula the batch does not count.",
      'Searched on persistence: in 3 of 4 spectra (75 %). It found no composition for it.',
      expect.stringContaining('Stamped as the 34S isotopologue')
    ])
  })
})

describe('holdingMarks', () => {
  it("leaves out the persistence admission, whose rule is one of the box's reasons", () => {
    const row = {
      consensus_tier: 'candidate',
      persistence: { n_present: 3, n_samples: 4, share: 0.75, formula: 'A1' },
      tier_reasons: [{ rule: 'persistence_only', detail: '', caps: true }],
      blend: { formulas: ['A1', 'B2'], axis: 'intensity' },
      // It moves nothing.
      flat_series: { verdict: 'flat' }
    }
    expect(holdingMarks(row).map(({ id }) => id)).toEqual(['blend'])
  })
})

describe('acrossReadings', () => {
  const group = (kind, ids, extra = {}) => ({
    group_id: `g-${kind}`,
    kind,
    members: ids.map((batch_peak_id) => ({ batch_peak_id })),
    ...extra
  })

  it('gives each reading its whole line, and the group of one that spans rows', () => {
    const row = {
      batch_peak_id: 'bp',
      series: { unit: 'CH2' },
      co_variation: { verdict: 'untestable' },
      batch_checks: { halogen_lock: { element: 'Br', verdict: 'locked' } },
      flat_series: null
    }
    const groups = [
      group('series', ['bp', 'bp-2'], { unit: 'CH2' }),
      group('check_pair', ['bp', 'bp-3'], { check: 'halogen_lock' }),
      // Of another batch peak: not this row's.
      group('co_variation', ['bp-4', 'bp-5'])
    ]
    const readings = acrossReadings(row, groups)

    expect(readings.map(({ id, group }) => [id, group?.group_id ?? null])).toEqual([
      ['series', 'g-series'],
      ['coVariation', null],
      ['facts', 'g-check_pair']
    ])
    expect(readings[0]).toMatchObject({
      label: 'Homologous series',
      text: "In the batch's CH2 series."
    })
  })
})

describe('batchDecisions', () => {
  const staged = (id, stage) => ({ sample_item_id: id, stage })

  it("counts each stage's samples, in the pass's order", () => {
    const members = [
      staged('a', 'series'),
      staged('b', 'known_species'),
      staged('c', null),
      staged('d', 'series')
    ]
    expect(batchDecisions({ consensus_formula: 'A1' }, members)).toEqual({
      known: true,
      decisions: [
        { stage: 'known_species', label: 'Decide known species', count: 1, ids: ['b'] },
        { stage: 'series', label: 'Detect series', count: 2, ids: ['a', 'd'] }
      ],
      uncounted: []
    })
  })

  it('says a pin is not counted, and an earlier run keeps no stages', () => {
    const pinned = batchDecisions({ consensus_formula: 'A1', curated: true }, [], { known: false })
    expect(pinned.known).toBe(false)
    expect(pinned.decisions).toEqual([])
    expect(pinned.uncounted).toEqual([
      'A1 is pinned by hand for the batch. The samples a pin changes carry no mark of it, ' +
        'so they are not counted here.'
    ])
  })
})
