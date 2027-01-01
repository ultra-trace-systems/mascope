import { describe, it, expect } from 'vitest'

import {
  DEFAULT_TIER_BANDS,
  bandMissed,
  bandsOf,
  barPosition,
  batchTile,
  EMPTY_REASONS,
  candidateHold,
  formatShare,
  holdCap,
  isotopeTile,
  M0_ABUNDANCE_TOOLTIP,
  memberLabel,
  orderedReasons,
  reasonGroup,
  reasonTone,
  shareDigits,
  whyTitle
} from '@/lib/panes/PanePeakAssign/card/cardReadings.js'
import { cappingRulesOf } from '@/lib/tierReasons'

// What the inspector card reads off a row, its run and its detail, as plain
// functions (docs/dev/assignment_ledger_and_card.md, section 4.1).

describe('bandsOf', () => {
  it("reads the run's own bands", () => {
    expect(bandsOf({ candidate: 0.5, assigned: 0.8 })).toEqual({
      candidate: 0.5,
      assigned: 0.8,
      own: true
    })
  })

  it("falls back to the engine's defaults, saying so", () => {
    for (const bands of [null, {}, { candidate: 0.5 }, { candidate: '0.5', assigned: 0.8 }]) {
      expect(bandsOf(bands)).toEqual({ ...DEFAULT_TIER_BANDS, own: false })
    }
    expect(DEFAULT_TIER_BANDS).toEqual({ candidate: 0.45, assigned: 0.75 })
  })

  it('places a share on the bar, inside it', () => {
    expect(barPosition(0.3)).toBe(30)
    expect(barPosition(1.4)).toBe(100)
    expect(barPosition(-0.1)).toBe(0)
  })
})

describe('whyTitle', () => {
  it("titles the box with the tier's short label", () => {
    expect(whyTitle('assigned')).toBe('Why assigned')
    expect(whyTitle('candidate')).toBe('Why candidate')
    expect(whyTitle('below_assignability')).toBe('Why below')
    expect(whyTitle('unassigned')).toBe('Why unassigned')
    expect(whyTitle(null)).toBe('Why unassigned')
  })
})

describe('the reasons', () => {
  const BAND = { rule: 'evidence_band', caps: false }
  const CAP = { rule: 'lone_peak', caps: true }
  const KEPT = { rule: 'corroborated', caps: false }
  const NONE = { rule: 'not_measured', caps: false }

  it('puts what holds the tier back first, each group in the order written', () => {
    expect(orderedReasons([KEPT, BAND, NONE, CAP])).toEqual([BAND, CAP, KEPT, NONE])
    expect(orderedReasons(null)).toEqual([])
  })

  it('gives each what it does to the tier', () => {
    expect([BAND, CAP, KEPT, NONE].map(reasonTone)).toEqual([
      'holds-back',
      'holds-back',
      'supports',
      'neutral'
    ])
  })
})

// What holds a candidate row at candidate, for the Why box's first line and
// the tier chip's hover (MAS-1296).
describe('candidateHold', () => {
  const BANDS = { candidate: 0.45, assigned: 0.75 }
  const BAND = { rule: 'evidence_band', label: 'evidence band', detail: '', caps: false }
  const LONE = { rule: 'lone_peak', label: 'one peak only', detail: 'one peak', caps: true }
  const RIVALS = {
    rule: 'candidate_density',
    label: 'rivals left standing',
    detail: "3 formulas this peak's evidence could not separate",
    caps: true
  }
  const RADICAL = {
    rule: 'odd_electron',
    label: 'radical neutral',
    detail: 'C10H11 is an odd-electron neutral',
    caps: true
  }
  const KEPT = { rule: 'no_close_rival', label: 'no close rival', detail: '', caps: false }
  const follows = (caps) => ({ rule: 'inherited_from_owner', label: 'inherits from its M0', caps })
  const hold = (options) => candidateHold({ tier: 'candidate', bands: BANDS, ...options })

  it('names every rule that holds the row, with the measure it turned on', () => {
    expect(hold({ reasons: [KEPT, LONE, RIVALS], evidence: 0.9 })).toEqual({
      text: 'Held at candidate: one peak only, rivals left standing (3 formulas)',
      lead: 'Held at candidate: one peak only, rivals left standing (3 formulas)',
      caps: [LONE, RIVALS],
      viaM0: false,
      m0Capped: false,
      band: false
    })
  })

  it("leaves out a formula the sentence names, which is the row's own", () => {
    expect(hold({ reasons: [RADICAL], evidence: 0.9 }).text).toBe(
      'Held at candidate: radical neutral'
    )
  })

  it('leads with the band where the evidence is under the assigned one, then the rules', () => {
    const result = hold({ reasons: [BAND, LONE], evidence: 0.6 })
    expect(result.text).toBe(
      'Held at candidate: evidence 60% is under the assigned band of 75%; also one peak only'
    )
    expect(result.band).toBe(true)
  })

  it('writes the evidence finely enough not to read as the band', () => {
    expect(hold({ reasons: [BAND], evidence: 0.746 }).text).toBe(
      'Held at candidate: evidence 74.6% is under the assigned band of 75.0%'
    )
  })

  // A candidate row under the candidate band was not held there by the band:
  // something put it up, and the line must not say the band held it.
  it('does not name the assigned band for evidence under the candidate one', () => {
    expect(hold({ reasons: [BAND], evidence: 0.3 }).band).toBe(false)
  })

  it("reads an isotopologue's hold off its M0", () => {
    const result = hold({
      reasons: [follows(true)],
      ownerReasons: [BAND, LONE],
      ownerEvidence: 0.9
    })
    expect(result.text).toBe('Held at candidate with its M0: one peak only')
    expect(result.viaM0).toBe(true)
    // The Why box lists the M0's reasons below, so its line leaves them out;
    // the chip's hover has no list and keeps them.
    expect(result.lead).toBe('Held at candidate with its M0')
    expect(holdCap(result).tooltip).toBe('Held at candidate with its M0: one peak only')
    // Before the M0's detail arrives.
    expect(hold({ reasons: [follows(true)] })).toMatchObject({
      text: 'Held at candidate with its M0',
      lead: 'Held at candidate with its M0'
    })
  })

  // The run marks the inherited reason as capping only where a rule capped
  // the M0 (tiering.py): an M0 its band alone holds still holds its
  // isotopologue, and the line says so with the M0's evidence.
  it("names the M0's band for an isotopologue its M0's band alone holds", () => {
    const result = hold({
      reasons: [follows(false)],
      ownerReasons: [BAND, KEPT],
      evidence: 0.2,
      ownerEvidence: 0.749
    })
    expect(result.text).toBe(
      'Held at candidate with its M0: evidence 74.9% is under the assigned band of 75.0%'
    )
    expect(result).toMatchObject({
      lead: 'Held at candidate with its M0',
      viaM0: true,
      m0Capped: false,
      band: true,
      caps: []
    })
  })

  it("names the M0's band beside the rule that capped it", () => {
    expect(
      hold({ reasons: [follows(true)], ownerReasons: [BAND, LONE], ownerEvidence: 0.6 }).text
    ).toBe(
      'Held at candidate with its M0: evidence 60% is under the assigned band of 75%; also one peak only'
    )
  })

  it("says no reason is recorded where the isotopologue's M0 names none", () => {
    // No reason in the list says so, so the Why box's line does.
    const text = 'Held at candidate with its M0: no reason recorded for the M0'
    expect(hold({ reasons: [follows(false)], ownerReasons: [KEPT] })).toMatchObject({
      text,
      lead: text
    })
  })

  it("says a row stands on the batch's decision rather than held", () => {
    const decided = { rule: 'batch_known_species', label: 'batch known species', caps: false }
    const result = hold({ reasons: [BAND, decided], evidence: 0.3 })
    expect(result.text).toMatch(/^At candidate on the batch's decision/)
    expect(result.lead).toBe(result.text)
  })

  // Strip isotopologue rows can take a row the decision wrote as a parent
  // (mascope#3736): the M0's one reason caps nothing, and is still a reason.
  describe("where the batch's decision put the M0 at candidate", () => {
    const DECIDED = { rule: 'batch_known_species', label: 'batch known species', caps: false }
    const text =
      "At candidate with its M0, on the batch's decision: the batch found this listed compound present across its samples"
    const expected = { text, lead: text, caps: [], viaM0: true, m0Capped: false, band: false }

    it('says so of its isotopologue, whose chip wears no cap mark', () => {
      const result = hold({ reasons: [follows(false)], ownerReasons: [DECIDED] })
      expect(result).toEqual(expected)
      // As on the M0's own card: nothing holds either row down.
      expect(holdCap(result)).toBeNull()
      const own = hold({ reasons: [DECIDED] })
      const ownText = text.replace(' with its M0,', '')
      expect(own).toEqual({ ...expected, text: ownText, lead: ownText, viaM0: false })
      expect(holdCap(own)).toBeNull()
    })

    it('keeps the short line until the detail of the M0 arrives', () => {
      const result = hold({ reasons: [follows(false)], ownerReasons: [] })
      expect(result).toMatchObject({
        text: 'Held at candidate with its M0',
        lead: 'Held at candidate with its M0'
      })
      expect(holdCap(result)).toBeNull()
    })

    // An M0 the decision only lifted keeps its earlier reasons, and its own
    // card names the decision all the same, then the caps it also lists; the
    // band is not named, since the decision put the row there.
    it('names the decision over the band, then the caps the M0 also lists', () => {
      const reasons = [BAND, LONE, DECIDED]
      const capped = `${text}; also held by one peak only`
      const result = hold({ reasons: [follows(true)], ownerReasons: reasons, ownerEvidence: 0.6 })
      expect(result).toEqual({ ...expected, text: capped, caps: [LONE], m0Capped: true })
      expect(holdCap(result)).toEqual({
        label: 'Held down by: one peak only, via its M0',
        tooltip: capped
      })
      const own = hold({ reasons, evidence: 0.6 })
      const ownText = capped.replace(' with its M0,', '')
      expect(own).toEqual({
        text: ownText,
        lead: ownText,
        caps: [LONE],
        viaM0: false,
        m0Capped: false,
        band: false
      })
      expect(holdCap(own)).toEqual({ label: 'Held down by: one peak only', tooltip: ownText })
    })

    // The issue's probe (mascope#3762): an M0 at candidate on the decision
    // that a radical-neutral cap also holds. Its card, the ledger and its
    // isotopologue's card, before and after the M0's detail, all mark it.
    describe('where a rule also caps the M0', () => {
      const RULES = ['odd_electron', 'batch_known_species']
      const ownerReasons = [RADICAL, DECIDED]

      it("marks the M0's own card with the rule, after the decision", () => {
        const own = hold({ reasons: ownerReasons, evidence: 0.3 })
        expect(own.text).toBe(
          "At candidate on the batch's decision: the batch found this listed compound present across its samples; also held by radical neutral"
        )
        expect(own.lead).toBe(own.text)
        expect(own.caps).toEqual([RADICAL])
        expect(holdCap(own).label).toBe('Held down by: radical neutral')
      })

      it('names the rule the ledger names (cappingRulesOf, unchanged)', () => {
        expect(cappingRulesOf(RULES).map((rule) => rule.label)).toEqual(['radical neutral'])
      })

      it("marks its isotopologue before the M0's detail arrives", () => {
        const before = hold({ reasons: [follows(true)], ownerReasons: [] })
        expect(holdCap(before)).toEqual({
          label: 'Held down with its M0',
          tooltip: 'Held at candidate with its M0'
        })
      })

      it("keeps the isotopologue's mark after it, naming the M0's rule", () => {
        const after = hold({ reasons: [follows(true)], ownerReasons })
        expect(after).toMatchObject({
          text: `${text}; also held by radical neutral`,
          // The Why box lists the M0's reasons under its line.
          lead: text,
          caps: [RADICAL],
          viaM0: true,
          m0Capped: true,
          band: false
        })
        expect(holdCap(after).label).toBe('Held down by: radical neutral, via its M0')
      })

      // The run marks the inherited reason as capping only where a rule
      // capped the M0 (tiering.py); the M0's rules are named either way.
      it("reads m0Capped off the isotopologue's inherited reason", () => {
        expect(hold({ reasons: [follows(false)], ownerReasons }).m0Capped).toBe(false)
      })
    })

    // Each cap after the decision is named with the measure it turned on, as
    // on a row the decision did not put there.
    it('names a cap after the decision with its measure', () => {
      const ownerReasons = [RIVALS, DECIDED]
      const named = 'also held by rivals left standing (3 formulas)'
      const own = hold({ reasons: ownerReasons, evidence: 0.9 })
      expect(own.text).toBe(`${text.replace(' with its M0,', '')}; ${named}`)
      expect(holdCap(own).label).toBe('Held down by: rivals left standing')
      const after = hold({ reasons: [follows(true)], ownerReasons })
      expect(after.text).toBe(`${text}; ${named}`)
    })

    it("still names the isotopologue's own cap first", () => {
      expect(hold({ reasons: [follows(false), LONE], ownerReasons: [DECIDED] })).toMatchObject({
        text: 'Held at candidate: one peak only',
        caps: [LONE],
        viaM0: false
      })
    })
  })

  it('says no reason is recorded where the judged row names none', () => {
    expect(hold({ reasons: [KEPT], evidence: 0.9 }).text).toBe(
      'Held at candidate: no reason recorded for this row'
    )
  })

  it('is null off candidate, and on a row no pass judged', () => {
    expect(hold({ tier: 'assigned', reasons: [LONE] })).toBeNull()
    expect(hold({ tier: 'below_assignability', reasons: [LONE] })).toBeNull()
    expect(hold({ reasons: [] })).toBeNull()
    expect(hold({ reasons: null })).toBeNull()
  })

  it('gives the tier chip a cap mark for a rule, none for the band alone', () => {
    expect(holdCap(hold({ reasons: [LONE, RIVALS], evidence: 0.9 }))).toEqual({
      label: 'Held down by: one peak only, rivals left standing',
      tooltip: 'Held at candidate: one peak only, rivals left standing (3 formulas)'
    })
    expect(holdCap(hold({ reasons: [follows(true)] }))).toEqual({
      label: 'Held down with its M0',
      tooltip: 'Held at candidate with its M0'
    })
    expect(holdCap(hold({ reasons: [BAND], evidence: 0.6 }))).toBeNull()
    expect(
      holdCap(hold({ reasons: [follows(false)], ownerReasons: [BAND], ownerEvidence: 0.6 }))
    ).toBeNull()
    expect(holdCap(null)).toBeNull()
  })
})

describe('the evidence against the band it misses', () => {
  const BANDS = { candidate: 0.45, assigned: 0.75 }

  it('finds the edge of the band the evidence falls short of', () => {
    expect(bandMissed(0.746, BANDS)).toBe(0.75)
    expect(bandMissed(0.45, BANDS)).toBe(0.75)
    expect(bandMissed(0.3, BANDS)).toBe(0.45)
    expect(bandMissed(0.75, BANDS)).toBeNull()
    expect(bandMissed(null, BANDS)).toBeNull()
  })

  it('takes as many decimals as it needs not to read as the band (tiering._digits)', () => {
    expect(shareDigits(0.3, 0.45)).toBe(0)
    expect(shareDigits(0.746, 0.75)).toBe(1)
    expect(shareDigits(0.7496, 0.75)).toBe(2)
    expect(shareDigits(0.9, null)).toBe(0)
    expect(formatShare(0.746, 1)).toBe('74.6%')
    expect(formatShare(0.3)).toBe('30%')
    expect(formatShare(null)).toBe('-')
  })
})

describe('reasonGroup', () => {
  const CHANNELS = { kind: 'channels', members: [{ batch_peak_id: 'a' }] }
  const SERIES = { kind: 'series', unit: 'CH2', members: [{ batch_peak_id: 'b' }] }

  it('finds the group a second channel or a series spans', () => {
    expect(reasonGroup({ rule: 'corroborated' }, [SERIES, CHANNELS])).toBe(CHANNELS)
    expect(reasonGroup({ rule: 'series_anchor' }, [CHANNELS, SERIES])).toBe(SERIES)
  })

  it('finds none for another reason, an empty group or no groups', () => {
    expect(reasonGroup({ rule: 'lone_peak' }, [CHANNELS])).toBeNull()
    expect(reasonGroup({ rule: 'corroborated' }, [{ kind: 'channels', members: [] }])).toBeNull()
    expect(reasonGroup({ rule: 'corroborated' }, null)).toBeNull()
  })

  // A peak's formula lattice can reach several series; the reason is about
  // the row's own, the detail's `batch_series`.
  describe('where the peak sits in several series', () => {
    const member = [{ batch_peak_id: 'b' }]
    const O_SERIES = {
      kind: 'series',
      unit: 'O',
      root_batch_peak_id: 'r1',
      ionization_mechanism_id: 'm1',
      members: member
    }
    const CH2_SERIES = {
      kind: 'series',
      unit: 'CH2',
      root_batch_peak_id: 'r2',
      ionization_mechanism_id: 'm1',
      members: member
    }
    const CH2_OTHER_MECHANISM = { ...CH2_SERIES, ionization_mechanism_id: 'm2' }
    const series = (record) => reasonGroup({ rule: 'series_anchor' }, groups, record)
    const groups = [O_SERIES, CH2_OTHER_MECHANISM, CH2_SERIES]

    it("finds the row's own by unit and mechanism", () => {
      expect(series({ unit: 'CH2', root_batch_peak_id: 'r2', ionization_mechanism_id: 'm1' })).toBe(
        CH2_SERIES
      )
      expect(series({ unit: 'O', root_batch_peak_id: 'r1', ionization_mechanism_id: 'm1' })).toBe(
        O_SERIES
      )
      expect(series({ unit: 'CH2', root_batch_peak_id: 'r2', ionization_mechanism_id: 'm2' })).toBe(
        CH2_OTHER_MECHANISM
      )
    })

    // The batch serves one group per lattice, rooted at its lightest root
    // (`batch_series._distinct`): a record naming the lattice's second root
    // still reads that group.
    it("finds the lattice's group where the record names another root of it", () => {
      const LATTICE = {
        kind: 'series',
        unit: 'CH2',
        root_batch_peak_id: 'R1',
        ionization_mechanism_id: 'm1',
        members: [
          { batch_peak_id: 'R1', step: 0 },
          { batch_peak_id: 'A', step: 1 },
          { batch_peak_id: 'R2', step: 3 },
          { batch_peak_id: 'B', step: 4 }
        ]
      }
      const record = { unit: 'CH2', root_batch_peak_id: 'R2', ionization_mechanism_id: 'm1' }
      expect(reasonGroup({ rule: 'series_anchor' }, [O_SERIES, LATTICE], record)).toBe(LATTICE)
    })

    it('finds none where the batch serves no group of that series', () => {
      expect(series({ unit: 'H2O', root_batch_peak_id: 'r2' })).toBeNull()
      expect(series({ unit: 'O', ionization_mechanism_id: 'm2' })).toBeNull()
    })

    it("guesses none among several without the row's series", () => {
      expect(series(null)).toBeNull()
      expect(reasonGroup({ rule: 'series_anchor' }, [CHANNELS, O_SERIES], null)).toBe(O_SERIES)
    })
  })

  it("labels a series member by its step in the group's unit, another by its channel", () => {
    expect(memberLabel({ step: 0 }, SERIES)).toBe('root')
    expect(memberLabel({ step: 2 }, SERIES)).toBe('+2 CH2')
    expect(memberLabel({ step: -1 }, SERIES)).toBe('\u22121 CH2')
    expect(memberLabel({ step: 1 }, { ...SERIES, unit: 'O' })).toBe('+1 O')
    expect(memberLabel({ mechanism: '[M+NO3]-', formula: 'X' }, CHANNELS)).toBe('[M+NO3]-')
    expect(memberLabel({ formula: 'C3H4O4' }, CHANNELS)).toBe('C3H4O4')
  })
})

describe('isotopeTile', () => {
  it('counts the lines found of those predicted, with the abundance error', () => {
    expect(
      isotopeTile({
        family: [{}, {}, {}],
        missing: [{ state: 'absent' }, { state: 'untestable' }],
        recorded: true,
        abundanceError: -0.031
      })
    ).toEqual({
      value: '2 of 4',
      caption: 'abundance off by 3.10% · 1 not found · 1 not tested',
      captionTooltip: null,
      tooltip: '2 of 4 predicted isotope peaks found',
      found: 2,
      predicted: 4
    })
    expect(
      isotopeTile({ family: [{}], missing: [{ state: 'absent' }], recorded: true }).tooltip
    ).toBe('0 of 1 predicted isotope peak found')
  })

  it('reads N of N only where the record lists no isotope as not found', () => {
    const tile = isotopeTile({ family: [{}, {}, {}, {}], missing: [], recorded: true })
    expect(tile.value).toBe('3 of 3')
    expect(tile.caption).toBe('isotope peaks found of those predicted')
    expect(tile.predicted).toBe(3)
  })

  it("reads the M0's abundance error as a dash: the other lines are measured against it", () => {
    const tile = isotopeTile({
      family: [{}, {}],
      missing: [],
      abundanceError: 0,
      reference: true
    })
    expect(tile.caption).toBe('abundance error -')
    expect(tile.captionTooltip).toBe(M0_ABUNDANCE_TOOLTIP)
    expect(tile.captionTooltip).toContain('the other isotopes are measured against')
  })

  it('keeps a zero on any other line, whose error really is zero', () => {
    const tile = isotopeTile({ family: [{}, {}], missing: [], abundanceError: 0 })
    expect(tile.caption).toBe('abundance off by 0.00%')
    expect(tile.captionTooltip).toBeNull()
  })

  it('says a lone M0 is all there is', () => {
    const tile = isotopeTile({
      family: [{}],
      missing: [],
      recorded: true,
      abundanceError: null
    })
    expect(tile.value).toBe('M0 only')
    expect(tile.caption).toBe('no isotope peak found or asked for')
    expect(tile.tooltip).toBe(
      'No isotope peak was found or asked for: only the main peak, M0, is measured'
    )
  })
})

// mascope#3765: an isotope peak whose M0 has no row is no M0 standing alone.
describe('isotopeTile on a family with no head', () => {
  it('names the isotope and says its M0 has no row, whatever else it is given', () => {
    const tile = isotopeTile({
      family: [{}],
      missing: [{ line: '81Br' }],
      recorded: true,
      abundanceError: 0.1,
      reference: true,
      asked: [],
      gate: { min_relative_abundance: 0.01 },
      headed: false,
      label: '[13C]'
    })
    expect(tile).toMatchObject({
      value: '[13C]',
      caption: 'its M0 has no row in this run',
      captionTooltip: null,
      found: 0,
      predicted: null,
      headless: true
    })
    expect(tile.tooltip).toContain('This peak is an isotope peak of the formula')
    expect(tile.tooltip).toContain('the formula to no main peak (M0)')
    expect(JSON.stringify(tile)).not.toContain('M0 only')
    expect(JSON.stringify(tile)).not.toContain('isotope line')
  })

  it('reads "isotope peak" where the row names no isotope', () => {
    expect(isotopeTile({ family: [{}], missing: [], headed: false }).value).toBe('isotope peak')
  })

  it('leaves a headed family to the count, as before', () => {
    const tile = isotopeTile({ family: [{}], missing: [], recorded: true, label: '[13C]' })
    expect(tile.value).toBe('M0 only')
    expect(tile.headless).toBeUndefined()
  })
})

describe('isotopeTile on a row with no record of the isotopes asked for', () => {
  const NO_RECORD =
    'There is no record of which isotopes a run asked for here, ' +
    'so none can be listed as not found and the count has no total.'

  it('gives the number found and no total', () => {
    expect(
      isotopeTile({ family: [{}, {}, {}, {}], missing: [], recorded: false, abundanceError: null })
    ).toEqual({
      value: '3 found',
      caption: 'isotope peaks found',
      captionTooltip: null,
      tooltip: `3 isotope peaks found\n${NO_RECORD}`,
      found: 3,
      predicted: null
    })
    expect(isotopeTile({ family: [{}, {}], missing: [], recorded: false }).tooltip).toBe(
      `1 isotope peak found\n${NO_RECORD}`
    )
  })

  it('keeps the abundance error in the caption, and its hover on the M0', () => {
    const child = isotopeTile({
      family: [{}, {}],
      missing: [],
      recorded: false,
      abundanceError: -0.031
    })
    expect(child.value).toBe('1 found')
    expect(child.caption).toBe('abundance off by 3.10%')
    const m0 = isotopeTile({
      family: [{}, {}],
      missing: [],
      recorded: false,
      abundanceError: 0,
      reference: true
    })
    expect(m0.caption).toBe('abundance error -')
    expect(m0.captionTooltip).toBe(M0_ABUNDANCE_TOOLTIP)
  })

  it('does not say whether any was asked for where none was found', () => {
    expect(
      isotopeTile({
        family: [{}],
        missing: [],
        recorded: false,
        abundanceError: 0,
        reference: true
      })
    ).toEqual({
      value: 'M0 only',
      caption: 'no isotope peak found',
      captionTooltip: null,
      tooltip: `No isotope peak was found: only the main peak, M0, is measured\n${NO_RECORD}`,
      found: 0,
      predicted: null
    })
  })

  // The M0's detail is not in: the count stands, but nothing says yet that
  // there is no record.
  it('gives no reason while the record is not known of', () => {
    const tile = isotopeTile({ family: [{}, {}], missing: [], recorded: null })
    expect(tile.value).toBe('1 found')
    expect(tile.tooltip).toBe('1 isotope peak found')
    expect(tile.predicted).toBeNull()
    expect(isotopeTile({ family: [{}], missing: [] }).tooltip).toBe(
      'No isotope peak was found: only the main peak, M0, is measured'
    )
  })
})

describe('isotopeTile on a run that recorded what it asked', () => {
  const asked = [{ state: 'found' }, { state: 'found' }, { state: 'absent' }]
  const gate = { snr: 100, detectSnr: 3, asksShare: 0.03 }
  const faint = { snr: 3.24, detectSnr: 10, asksShare: 3.08642 }

  it('counts the lines found of those asked, and says the lines under the gate were not asked', () => {
    const tile = isotopeTile({
      family: [{}, {}, {}],
      missing: [asked[2]],
      abundanceError: null,
      asked,
      gate
    })
    expect(tile.value).toBe('2 of 3')
    expect(tile.caption).toBe('1 not found')
    expect(tile.tooltip).toBe(
      '2 isotope peaks found of the 3 isotopes the run asked for\n' +
        'Isotopes predicted under SNR threshold 3 (M0 at 100) were not asked: this peak is too faint to show them. ' +
        'The run does not record how many there are.'
    )
  })

  it('counts a line found that the run did not ask for apart', () => {
    const tile = isotopeTile({
      family: [{}, {}, {}, {}],
      missing: [asked[2]],
      abundanceError: null,
      asked,
      gate,
      unasked: 1
    })
    expect(tile.value).toBe('2 of 3')
    expect(tile.caption).toBe('1 not found · 1 found, not asked')
    expect(tile.tooltip).toContain('1 more peak was found that the run did not ask for.')
  })

  // MAS-1476: a person assigned the peak of the isotope the run did not find.
  it("keeps the run's count where a person assigned the peak of an isotope it did not find", () => {
    const tile = isotopeTile({
      family: [{}, {}, {}],
      missing: [asked[2]],
      abundanceError: null,
      asked: asked.slice(1),
      gate,
      byHand: 1
    })
    expect(tile.value).toBe('1 of 2')
    expect(tile.found).toBe(1)
    expect(tile.caption).toBe('1 not found · 1 assigned by hand')
    expect(tile.tooltip).toBe(
      '1 isotope peak found of the 2 isotopes the run asked for\n' +
        'The count is what the run found: a person assigned the peak of 1 isotope it did not find.\n' +
        'Isotopes predicted under SNR threshold 3 (M0 at 100) were not asked: this peak is too faint to show them. ' +
        'The run does not record how many there are.'
    )
    const untested = isotopeTile({
      family: [{}, {}, {}],
      missing: [{ state: 'untestable' }],
      asked: asked.slice(1),
      gate,
      byHand: 1
    })
    expect(untested.caption).toBe('1 not tested · 1 assigned by hand')
  })

  it('does not count a peak assigned by hand as found on a record with no gate', () => {
    const tile = isotopeTile({
      family: [{}, {}, {}],
      missing: [{ state: 'absent' }],
      recorded: true,
      byHand: 1
    })
    expect(tile.value).toBe('1 of 2')
    expect(tile.caption).toBe('1 not found · 1 assigned by hand')
    expect(tile.tooltip).toBe(
      '1 of 2 predicted isotope peaks found\nThe count is what the run found: a person assigned the peak of 1 isotope it did not find.'
    )
  })

  it('says a lone M0 had nothing asked, and the threshold and its own signal-to-noise', () => {
    const tile = isotopeTile({
      family: [{}],
      missing: [],
      abundanceError: 0,
      reference: true,
      asked: [],
      gate: faint
    })
    expect(tile.value).toBe('M0 only')
    expect(tile.caption).toBe('none asked: all under SNR threshold 10 (M0 at 3.2)')
    expect(tile.tooltip).toBe(
      'No isotope was asked for. ' +
        'Isotopes predicted under SNR threshold 10 (M0 at 3.2) were not asked: this peak is too faint to show them. ' +
        'The run does not record how many there are.'
    )
    const found = isotopeTile({
      family: [{}, {}],
      missing: [],
      asked: [],
      gate: faint,
      unasked: 1
    })
    expect(found.value).toBe('1 found')
    expect(found.found).toBe(1)
    expect(found.caption).toBe('none asked: all under SNR threshold 10 (M0 at 3.2)')
  })

  it('gives the share of M0, and why, where the peak has no signal-to-noise', () => {
    const noSnr = { snr: null, detectSnr: null, asksShare: 0.1 }
    const tile = isotopeTile({ family: [{}], missing: [], asked: [], gate: noSnr })
    expect(tile.caption).toBe('none asked: all under 10% of M0')
    // The gate is a fixed share there: it says nothing of how faint the peak is
    const notAsked =
      'Isotopes predicted under 10% of M0 were not asked. ' +
      'The file records no signal-to-noise for this peak, so the run asks for isotopes by their share of M0 alone. ' +
      'The run does not record how many there are.'
    expect(tile.tooltip).toBe(`No isotope was asked for. ${notAsked}`)
    const tooltip = (line) =>
      isotopeTile({ family: [{}, {}], missing: [], asked: [line], gate: noSnr }).tooltip
    const found = '1 isotope peak found of the 1 isotope the run asked for\n'
    expect(tooltip({ state: 'found', predicted_share: 0.3196 })).toBe(`${found}${notAsked}`)
    expect(tooltip({ state: 'found', tof_m2: true, predicted_share: 0.05 })).toBe(
      `${found}${notAsked} On a TOF the run always asks for the M+2 isotope of a bromine or chlorine formula, whatever its height.`
    )
    expect(tooltip({ state: 'found', bromine_m2: true, predicted_share: 0.05 })).toBe(
      `${found}${notAsked} The run asks for the 81Br isotope of a bromine formula whenever it would be large enough to be in the peak list.`
    )
  })

  it('names the count by isotope peaks where nothing else fills the caption', () => {
    const tile = isotopeTile({ family: [{}, {}], missing: [], asked: [asked[0]], gate })
    expect(tile.caption).toBe('isotope peaks found of those asked')
    expect(tile.tooltip).toMatch(/^1 isotope peak found of the 1 isotope the run asked for\n/)
  })

  it("says a TOF asks the reading's own M+2 isotope only where it is under the gate", () => {
    const tooltip = (line) =>
      isotopeTile({
        family: [{}, {}],
        missing: [],
        asked: [{ state: 'found', ...line }],
        gate: { snr: 8, detectSnr: 3, asksShare: 0.375 }
      }).tooltip
    // A chloride's M+2, under the gate: the sentence comes last
    expect(tooltip({ tof_m2: true, predicted_share: 0.3196 })).toMatch(
      /The run does not record how many there are\. On a TOF the run always asks for the M\+2 isotope of a bromine or chlorine formula, whatever its height\.$/
    )
    // A bromide's clears the gate, as any asked line does at the gate itself
    expect(tooltip({ tof_m2: true, predicted_share: 0.9728 })).not.toContain('M+2')
    expect(tooltip({ tof_m2: true, predicted_share: 0.375 })).not.toContain('M+2')
    expect(tooltip({ predicted_share: 0.3196 })).not.toContain('M+2')
  })
})

describe('batchTile', () => {
  const lines = (tile) => tile.lines.map(({ label, value }) => [label, value])

  it('lays the samples and the readings out as two labelled lines', () => {
    const tile = batchTile({ present: 7, total: 9, readings: 2, inBatch: true })
    expect(lines(tile)).toEqual([
      ['Samples it is in', '7 of 9'],
      ['Batch readings', '2']
    ])
    expect(tile.lines[0].tooltip).toBe('The batch peak is in 7 of 9 samples')
    expect(tile.lines[1].tooltip).toBe(
      '2 readings of the batch stages, listed under Across the batch'
    )
    const one = batchTile({ present: 1, total: null, readings: 1, inBatch: true })
    expect(lines(one)).toEqual([
      ['Samples it is in', '1'],
      ['Batch readings', '1']
    ])
    expect(one.lines[0].tooltip).toBe('The batch peak is in 1 sample')
    expect(one.lines[1].tooltip).toMatch(/^1 reading of/)
  })

  it('takes a counted batch peak as one, whatever else the detail serves', () => {
    expect(lines(batchTile({ present: 3, total: 4, readings: 0, inBatch: false }))).toEqual([
      ['Samples it is in', '3 of 4'],
      ['Batch readings', '0']
    ])
  })

  it('gives the reason where the count is unknown, and where there is no batch peak', () => {
    const uncounted = batchTile({ present: null, total: null, readings: 3, inBatch: true })
    expect(lines(uncounted)).toEqual([
      ['Samples it is in', '—'],
      ['Batch readings', '3']
    ])
    expect(uncounted.lines[0].tooltip).toBe(EMPTY_REASONS.samples)
    expect(
      batchTile({ present: null, total: null, readings: 0, inBatch: true }).lines
    ).toHaveLength(2)
    expect(batchTile({ present: null, total: null, readings: 0, inBatch: false })).toEqual({
      lines: null,
      value: '—',
      caption: 'in no batch peak',
      tooltip: EMPTY_REASONS.noBatchPeak
    })
  })
})
