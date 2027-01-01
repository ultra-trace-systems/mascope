import { describe, it, expect } from 'vitest'

import {
  askedLineOf,
  askedNumbers,
  envelopeGate,
  foundElsewhereLines,
  foundPatternShare,
  hasEnvelopeRecord,
  everyIsotopeAsked,
  listableNotAsked,
  noneAskedSummary,
  notAskedLeftOut,
  notAskedLineOf,
  notAskedLines,
  notAskedNote,
  notAskedSummary,
  notAskedTooltip,
  notFoundLineOf,
  notFoundLines,
  lineOwnerText,
  notFoundTooltip,
  notFoundWord,
  patternShareText,
  patternShareTotal,
  predictedLines,
  unlistedNotAskedText
} from '@/lib/predictedEnvelope'

// The lines a monoisotopic row's run asked the spectrum for, as the tiering
// pass records them in `provenance.predicted_envelope` (step 3.4e).

const line = (state, extra = {}) => ({
  line: '81Br',
  predicted_mz: 260.98023,
  predicted_share: 0.9728,
  state,
  ...extra
})

describe('hasEnvelopeRecord', () => {
  it('is a record that lists its lines, with or without any, and with no gate', () => {
    expect(hasEnvelopeRecord({ predicted_envelope: { lines: [line('found')] } })).toBe(true)
    expect(hasEnvelopeRecord({ predicted_envelope: { lines: [] } })).toBe(true)
  })

  it('is not a row with no record, or one that lists no lines', () => {
    expect(hasEnvelopeRecord(null)).toBe(false)
    expect(hasEnvelopeRecord({})).toBe(false)
    expect(hasEnvelopeRecord({ predicted_envelope: { asks_share: 0.1 } })).toBe(false)
  })
})

describe('predictedLines', () => {
  it('reads the lines a row was asked for, in order', () => {
    const lines = [line('found', { line: '13C' }), line('absent')]
    expect(predictedLines({ predicted_envelope: { lines } })).toEqual(lines)
  })

  it('reads none from a row no run asked', () => {
    expect(predictedLines(null)).toEqual([])
    expect(predictedLines({})).toEqual([])
    expect(predictedLines({ predicted_envelope: { lines: 'no' } })).toEqual([])
  })

  it('skips an entry with no predicted m/z or share', () => {
    const lines = [
      null,
      { state: 'absent' },
      line('absent', { predicted_mz: null }),
      line('absent', { predicted_share: null })
    ]
    expect(predictedLines({ predicted_envelope: { lines } })).toEqual([])
  })
})

describe('notFoundLines', () => {
  it('keeps the absent and untestable lines, not the found ones', () => {
    const absent = line('absent')
    const untestable = line('untestable', { line: '13C', untestable: 'artifact' })
    const provenance = { predicted_envelope: { lines: [line('found'), absent, untestable] } }
    expect(notFoundLines(provenance)).toEqual([absent, untestable])
  })
})

describe('what a line not found says', () => {
  it('is not found where nothing was there, and not tested where nothing could be read', () => {
    expect(notFoundWord(line('absent'))).toBe('not found')
    expect(notFoundWord(line('untestable'))).toBe('not tested')
  })

  it('says an absent line holds the row at candidate at most, and why the run asked it', () => {
    // At most: a row its evidence put below candidate stays there.
    const asked = notFoundTooltip(line('absent', { expected_snr: 97.28 }))
    expect(asked).toContain("no peak sits within the run's window around this predicted isotope")
    expect(asked).toContain('keeps the row at candidate at most')
    expect(asked).toContain("The spectrum should show it at this peak's signal-to-noise.")
    expect(notFoundTooltip(line('absent', { tof_m2: true }))).toContain(
      'On a TOF a bromine or chlorine formula must show its own M+2 isotope'
    )
    expect(notFoundTooltip(line('absent', { bromine_m2: true, expected_snr: 4.9 }))).toContain(
      'A bromine formula must show its own 81Br isotope, nearly as tall as its M0.'
    )
  })

  it('says a line on a peak with no signal-to-noise was asked by its share alone', () => {
    // No expected signal-to-noise: the gate asked the line from the share the
    // run recorded, and the peak has no signal-to-noise to speak of.
    const provenance = { predicted_envelope: { snr: null, asks_share: 0.1, lines: [] } }
    const tip = notFoundTooltip(line('absent'), provenance)
    expect(tip).toContain(
      'The file records no signal-to-noise for this peak, so the run asks for every isotope from 10% of M0.'
    )
    expect(tip).not.toContain("this peak's signal-to-noise")
    expect(tip).toContain('keeps the row at candidate at most')
    expect(
      notFoundTooltip(line('absent'), { predicted_envelope: { asks_share: 0.025 } })
    ).toContain('from 2.5% of')
    // A record that does not say the share still says how the line was asked.
    expect(notFoundTooltip(line('absent'))).toContain('asks for isotopes by their share of M0')
  })

  it('says an untested line takes nothing, and why it could not be read', () => {
    const artifact = notFoundTooltip(line('untestable', { untestable: 'artifact' }))
    expect(artifact).toContain("only an artifact's peak")
    expect(artifact).not.toContain('candidate')
    expect(artifact).toContain('where the isotope should be')
    const range = notFoundTooltip(line('untestable', { untestable: 'out_of_range' }))
    expect(range).toContain('the isotope falls outside the m/z range')
    expect(range).toContain('the spectrum to have measured')
    expect(range).not.toContain('never')
    const neighbour = notFoundTooltip(
      line('untestable', { untestable: 'neighbour', height_ratio: 9.93 })
    )
    expect(neighbour).toBe(
      'Not tested: a peak 9.9 times its predicted height sits within one peak width, so the isotope cannot be told apart from it. This is not evidence against the assignment.'
    )
    expect(
      notFoundTooltip(line('untestable', { untestable: 'neighbour', height_ratio: null }))
    ).toContain('a peak taller than the isotope can be sits within one peak width')
  })

  it("names the reading whose isotope line an untested line's peak is (MAS-1518)", () => {
    const owned = line('untestable', {
      untestable: 'owner_line',
      owner: 'C6H18O3Si3',
      owner_line: '30Si'
    })
    expect(lineOwnerText(owned)).toBe("C6H18O3Si3's 30Si line")
    expect(notFoundTooltip(owned)).toBe(
      "Not tested: the peak where it should be is C6H18O3Si3's 30Si line, which that formula's own pattern explains, so it is not counted for this one. This is not evidence against the assignment."
    )
    expect(lineOwnerText({ ...owned, owner_line: undefined })).toBe("C6H18O3Si3's line")
    expect(lineOwnerText({ ...owned, owner: undefined })).toBeNull()
    expect(lineOwnerText({ ...owned, untestable: 'artifact' })).toBeNull()
    expect(lineOwnerText({ ...owned, state: 'found' })).toBeNull()
    // A record from before MAS-1518 names no owner, and reads as it did.
    expect(notFoundTooltip({ ...owned, untestable: 'artifact' })).toContain(
      "only an artifact's peak"
    )
  })

  it("says an absent line's window is the match window or half the peak width", () => {
    expect(notFoundTooltip(line('absent'))).toContain(
      "within the run's window around this predicted isotope (its match window, or half the peak width where that is wider)"
    )
  })
})

// What the record says of the gate, and of the lines under it, which it does
// not list (MAS-1341).
describe('the gate and the lines not asked', () => {
  const record = (extra = {}) => ({
    predicted_envelope: { snr: 8, detect_snr: 3, asks_share: 0.375, lines: [], ...extra }
  })

  it('reads the gate off the record, and nothing where the run asked nothing', () => {
    expect(envelopeGate(record())).toEqual({ snr: 8, detectSnr: 3, asksShare: 0.375 })
    expect(envelopeGate(record({ snr: null, detect_snr: null, asks_share: 0.1 }))).toEqual({
      snr: null,
      detectSnr: null,
      asksShare: 0.1
    })
    expect(envelopeGate(null)).toBeNull()
    expect(envelopeGate({ predicted_envelope: { lines: [] } })).toBeNull()
    expect(envelopeGate({ predicted_envelope: { asks_share: 0.1 } })).toBeNull()
  })

  it('names the isotopes not asked by the abundance they were asked from', () => {
    expect(notAskedNote(record({ snr: 3.51, detect_snr: 10, asks_share: 2.849 }))).toBe(
      "Not asked: any isotope with abundance under 284.9% of M0. At the M0 peak's measured signal-to-noise of 3.5, such an isotope peak would be under the SNR threshold 10."
    )
    expect(notAskedNote(record({ snr: null, asks_share: 0.1 }))).toBe(
      'Not asked: any isotope with abundance under 10% of M0. The file records no signal-to-noise for this peak, so the run asks for isotopes by their share of M0 alone.'
    )
    expect(notAskedNote(null)).toBeNull()
    expect(notAskedNote(record({ lines: [line('absent')] }))).not.toContain('M+2')
  })

  // Its exception comes last, so "such an isotope peak" is not read as the M+2
  it("excepts a TOF's own M+2 isotope under the gate after the rest of the note", () => {
    const m2 = (predicted_share) => [
      line('absent', { line: '37Cl', tof_m2: true, predicted_share })
    ]
    const lines = m2(0.3196)
    expect(notAskedNote(record({ lines }))).toBe(
      "Not asked: any isotope with abundance under 37.5% of M0. At the M0 peak's measured signal-to-noise of 8, such an isotope peak would be under the SNR threshold 3. The exception is the formula's own M+2 isotope, which the run always asks for on a TOF."
    )
    expect(notAskedNote(record({ lines: m2(0.05), snr: null, asks_share: 0.1 }))).toBe(
      "Not asked: any isotope with abundance under 10% of M0. The file records no signal-to-noise for this peak, so the run asks for isotopes by their share of M0 alone. The exception is the formula's own M+2 isotope, which the run always asks for on a TOF."
    )
  })

  // The bromine rule's line is marked only where the gate would have left it
  it("excepts a bromine reading's own 81Br isotope under the gate", () => {
    const lines = [line('absent', { line: '81Br', bromine_m2: true, expected_snr: 2.6 })]
    expect(notAskedNote(record({ lines, asks_share: 1.2 }))).toBe(
      "Not asked: any isotope with abundance under 120% of M0. At the M0 peak's measured signal-to-noise of 8, such an isotope peak would be under the SNR threshold 3. The exception is a bromine formula's own 81Br isotope, which the run always asks for when it would be large enough to be in the peak list."
    )
  })

  // The run marks the M+2 whether or not the gate asks for it too
  it("makes no exception of a TOF's M+2 isotope that clears the gate", () => {
    const bromide = [line('absent', { tof_m2: true })]
    expect(notAskedNote(record({ lines: bromide }))).toBe(
      "Not asked: any isotope with abundance under 37.5% of M0. At the M0 peak's measured signal-to-noise of 8, such an isotope peak would be under the SNR threshold 3."
    )
    expect(notAskedNote(record({ lines: bromide, snr: null, asks_share: 0.1 }))).not.toContain(
      'M+2'
    )
    // From the gate's share itself the gate asks
    const atGate = [line('absent', { tof_m2: true, predicted_share: 0.375 })]
    expect(notAskedNote(record({ lines: atGate }))).not.toContain('M+2')
  })

  it('never rounds the share a very bright peak asks from to 0%', () => {
    expect(notAskedNote(record({ snr: 10000, detect_snr: 3, asks_share: 0.0003 }))).toBe(
      "Not asked: any isotope with abundance under 0.03% of M0. At the M0 peak's measured signal-to-noise of 10,000, such an isotope peak would be under the SNR threshold 3."
    )
    const under = (asks_share) => notAskedNote(record({ asks_share })).match(/under (\S+%)/)[1]
    expect(under(0.0000123)).toBe('0.0012%')
    expect(under(0.00345)).toBe('0.35%')
    expect(under(0.01)).toBe('1%')
    expect(under(0.0123)).toBe('1.2%')
  })

  it('says why a pattern reads M0 only, where the run asked no line', () => {
    expect(noneAskedSummary(record())).toBe(
      'None asked: every isotope beyond M0 is predicted too small to show at this peak, under SNR threshold 3 (M0 at 8)'
    )
    expect(noneAskedSummary(record({ snr: null, detect_snr: null, asks_share: 0.1 }))).toBe(
      'None asked: every isotope beyond M0 is predicted under 10% of M0. The file records no signal-to-noise for this peak, so the run asks for isotopes by their share of M0 alone.'
    )
    expect(noneAskedSummary(record({ lines: [line('absent')] }))).toBeNull()
    expect(noneAskedSummary(null)).toBeNull()
  })

  it('gives the numbers a line was asked at', () => {
    const provenance = record()
    expect(askedNumbers(line('absent', { expected_snr: 7.78 }), provenance)).toBe(
      'Asked: predicted at 97.3% of M0, expected signal-to-noise 7.8; the SNR threshold is 3.'
    )
    expect(askedNumbers(line('absent'), record({ snr: null, asks_share: 0.1 }))).toBe(
      'Asked: predicted at 97.3% of M0; the run asks for isotopes from 10% of M0.'
    )
    expect(askedNumbers(line('absent', { tof_m2: true }), provenance)).toContain(
      'on a TOF a bromine or chlorine formula must show its own M+2 isotope'
    )
    // The bromine rule asked it past the gate: not "expected 1.2; the SNR threshold is 3"
    expect(askedNumbers(line('absent', { bromine_m2: true, expected_snr: 1.2 }), provenance)).toBe(
      'Asked: predicted at 97.3% of M0, and a bromine formula must show its own 81Br isotope.'
    )
  })

  it("puts the numbers in a not-found line's hover text", () => {
    const tip = notFoundTooltip(line('absent', { expected_snr: 7.78 }), record())
    expect(tip).toContain('expected signal-to-noise 7.8; the SNR threshold is 3')
    // A TOF's M+2 line says its rule once, and its share
    const m2 = notFoundTooltip(line('absent', { tof_m2: true }), record())
    expect(m2.match(/own M\+2 isotope/g)).toHaveLength(1)
    expect(m2).toContain('Predicted at 97.3% of M0.')
    // So does a bromine reading's 81Br line, which the gate would have left
    const br = notFoundTooltip(line('absent', { bromine_m2: true, expected_snr: 1.2 }), record())
    expect(br.match(/own 81Br isotope/g)).toHaveLength(1)
    expect(br).toContain('Predicted at 97.3% of M0.')
    expect(br).not.toContain('SNR threshold')
  })

  it('finds the asked line an isotopologue row sits on, by its peak or its label', () => {
    const found = line('found', { line: '13C', peak_id: 'p-2' })
    const provenance = record({ lines: [found, line('absent')] })
    expect(askedLineOf({ sample_peak_id: 'p-2' }, provenance)).toBe(found)
    expect(askedLineOf({ sample_peak_id: 'p-9', isotope_label: '13C' }, provenance)).toBe(found)
    // An absent line has no row on it
    expect(askedLineOf({ sample_peak_id: 'p-9', isotope_label: '81Br' }, provenance)).toBeNull()
    expect(askedLineOf({ sample_peak_id: 'p-9', isotope_label: '18O' }, provenance)).toBeNull()
  })

  it("finds it by the matcher's nearer peak, before the peak the check read", () => {
    const near = line('found', { peak_id: 'p-tall', nearest_peak_id: 7 })
    const tall = line('found', { line: '13C2', peak_id: 'p-tall' })
    const row = (sample_peak_id) => ({ sample_peak_id, isotope_label: 'M+2' })
    expect(askedLineOf(row('7'), record({ lines: [near] }))).toBe(near)
    expect(askedLineOf(row(7), record({ lines: [near] }))).toBe(near)
    expect(askedLineOf(row('p-tall'), record({ lines: [near] }))).toBe(near)
    expect(askedLineOf(row('p-tall'), record({ lines: [near, tall] }))).toBe(tall)
  })
})

// MAS-1476: a person can assign the peak of an isotope the run asked for and
// did not find, under the record's label or a mass offset.
describe('notFoundLineOf', () => {
  const M0_MZ = 258.98227
  const record = ({ lines }) => ({ predicted_envelope: { snr: 100, asks_share: 0.03, lines } })
  const hand = (extra = {}) => ({ sample_peak_id: 'p-8', sample_peak_mz: 260.9801, ...extra })

  it('finds the entry by its label, whatever m/z the row sits at', () => {
    const absent = line('absent')
    const provenance = record({ lines: [line('found', { line: '13C', peak_id: 'p-2' }), absent] })
    expect(
      notFoundLineOf(hand({ isotope_label: '81Br', sample_peak_mz: 300 }), provenance, M0_MZ)
    ).toBe(absent)
  })

  it('finds an untested entry as it finds an absent one', () => {
    const untested = line('untestable', { untestable: 'artifact' })
    const provenance = record({ lines: [untested] })
    expect(notFoundLineOf(hand({ isotope_label: 'M+2' }), provenance, M0_MZ)).toBe(untested)
  })

  it('finds an offset label by the nominal mass, the nearest predicted m/z there', () => {
    const br = line('absent')
    // Another M+2 isotope, 34S, a little lighter than 81Br
    const s34 = line('absent', { line: '34S', predicted_mz: 260.97806 })
    const provenance = record({ lines: [s34, br] })
    expect(notFoundLineOf(hand({ isotope_label: 'M+2' }), provenance, M0_MZ)).toBe(br)
    expect(
      notFoundLineOf(hand({ isotope_label: 'M+2', sample_peak_mz: 260.9779 }), provenance, M0_MZ)
    ).toBe(s34)
  })

  it('matches nothing at another nominal mass, at the M0, or with no M0 m/z', () => {
    const provenance = record({ lines: [line('absent')] })
    expect(
      notFoundLineOf(hand({ isotope_label: 'M+1', sample_peak_mz: 259.9856 }), provenance, M0_MZ)
    ).toBeNull()
    expect(notFoundLineOf(hand({ sample_peak_mz: M0_MZ + 0.01 }), provenance, M0_MZ)).toBeNull()
    expect(notFoundLineOf(hand({ isotope_label: 'M+2' }), provenance, null)).toBeNull()
  })

  it('matches no found entry, and nothing where the run asked nothing', () => {
    const provenance = record({ lines: [line('found', { peak_id: 'p-3' })] })
    expect(notFoundLineOf(hand({ isotope_label: '81Br' }), provenance, M0_MZ)).toBeNull()
    expect(notFoundLineOf(hand({ isotope_label: '81Br' }), null, M0_MZ)).toBeNull()
  })
})

// MAS-1473: the lines the run found on a peak the reading does not hold.
describe('foundElsewhereLines', () => {
  const found = (line, peak_id) => ({
    line,
    predicted_mz: 101,
    predicted_share: 0.1,
    state: 'found',
    peak_id
  })
  const lines = (...entries) => ({ predicted_envelope: { lines: entries } })
  const family = [
    { sample_peak_id: 1, isotope_label: 'M0' },
    { sample_peak_id: 2, isotope_label: '13C' },
    { sample_peak_id: 3, isotope_label: null }
  ]

  it("leaves out the family's peaks, as text or a number, and its labels", () => {
    const other = found('81Br', '9')
    expect(foundElsewhereLines(lines(found('M+1', '2'), found('13C', '8'), other), family)).toEqual(
      [other]
    )
  })

  it("leaves out a line whose nearer peak is the family's, and keeps one whose is not", () => {
    const own = { ...found('81Br', '9'), nearest_peak_id: '3' }
    const other = { ...found('81Br', '9'), nearest_peak_id: '8' }
    const read = { ...found('81Br', '3'), nearest_peak_id: '8' }
    expect(foundElsewhereLines(lines(own, other, read), family)).toEqual([other])
  })

  it('leaves out a line with no peak, one not found, and a row with no record', () => {
    const absent = { ...found('81Br', '9'), state: 'absent' }
    expect(foundElsewhereLines(lines(found('81Br', null), absent), family)).toEqual([])
    expect(foundElsewhereLines(null, family)).toEqual([])
  })
})

// MAS-1368: a record from then on lists every isotope of the pattern the run
// did not ask for, and the sum of every isotope's share of M0.
describe('the isotopes a record lists as not asked', () => {
  const C13 = { line: '13C', predicted_mz: 259.98563, predicted_share: 0.0654, expected_snr: 0.16 }
  const BR81 = {
    line: '81Br',
    predicted_mz: 260.98023,
    predicted_share: 0.9728,
    expected_snr: 2.43
  }
  const O18 = {
    line: '18O',
    predicted_mz: 260.98652,
    predicted_share: 0.0122,
    under_list_floor: true
  }
  const record = (extra = {}) => ({
    predicted_envelope: {
      snr: 2.5,
      detect_snr: 3,
      asks_share: 1.2,
      lines: [],
      not_asked: [C13, BR81],
      pattern_share_total: 2.0382,
      ...extra
    }
  })

  it("reads the record's not-asked isotopes, and null where it lists none", () => {
    expect(notAskedLines(record())).toEqual([C13, BR81])
    expect(notAskedLines(record({ not_asked: [] }))).toEqual([])
    expect(notAskedLines(record({ not_asked: [C13, { line: 'x' }, null] }))).toEqual([C13])
    expect(notAskedLines(record({ not_asked: undefined }))).toBeNull()
    expect(notAskedLines(null)).toBeNull()
  })

  it("reads the pattern's total, and null where the record carries none", () => {
    expect(patternShareTotal(record())).toBe(2.0382)
    expect(patternShareTotal(record({ pattern_share_total: undefined }))).toBeNull()
    expect(patternShareTotal(record({ pattern_share_total: 0.5 }))).toBeNull()
    expect(patternShareTotal(null)).toBeNull()
  })

  it('says every isotope was asked where the record lists none, and why not otherwise', () => {
    expect(notAskedNote(record({ not_asked: [] }))).toBe(
      'Every isotope of the predicted pattern was asked for.'
    )
    expect(notAskedNote(record())).toBe(
      "Not asked: any isotope with abundance under 120% of M0. At the M0 peak's measured signal-to-noise of 2.5, such an isotope peak would be under the SNR threshold 3."
    )
  })

  it("adds the isotopes the peak list's floor left", () => {
    expect(notAskedNote(record({ not_asked: [C13, O18] }))).toMatch(
      / One more was not asked because the peak list keeps no peak that small near it\.$/
    )
    const two = [C13, O18, { ...O18, line: '17O' }]
    expect(notAskedNote(record({ not_asked: two, snr: null, asks_share: 0.1 }))).toMatch(
      /alone\. 2 more were not asked because the peak list keeps no peak that small near them\.$/
    )
  })

  it('says in numbers why one was not asked', () => {
    expect(notAskedTooltip(BR81, record())).toBe(
      'Not asked: predicted at 97.3% of M0, expected signal-to-noise 2.4, under the SNR threshold 3. Its absence is not evidence against the assignment.'
    )
    expect(notAskedTooltip(O18, record())).toBe(
      'Not asked: predicted at 1.2% of M0, smaller than any peak the peak list keeps near it, so it could not be in the list. Its absence is not evidence against the assignment.'
    )
    const noSnr = record({ snr: null, detect_snr: null, asks_share: 0.1 })
    expect(notAskedTooltip({ ...C13, expected_snr: undefined }, noSnr)).toBe(
      'Not asked: predicted at 6.5% of M0, under the 10% of M0 from which the run asks for isotopes. Its absence is not evidence against the assignment.'
    )
    expect(notAskedTooltip(C13, null)).toBe(
      'Not asked: predicted at 6.5% of M0. Its absence is not evidence against the assignment.'
    )
  })

  it('lists those of 0.1% of M0 or more by m/z, and counts the rest', () => {
    const tiny = { line: '2H', predicted_mz: 259.99, predicted_share: 0.0009 }
    const atFloor = { line: '17O', predicted_mz: 259.98, predicted_share: 0.001 }
    expect(listableNotAsked([BR81, tiny, C13, atFloor])).toEqual({
      listed: [atFloor, C13, BR81],
      unlisted: 1
    })
    expect(listableNotAsked(null)).toEqual({ listed: [], unlisted: 0 })
    expect(unlistedNotAskedText(1)).toBe(
      '1 more isotope not asked, each under 0.1% of M0, is not listed.'
    )
    expect(unlistedNotAskedText(0)).toBeNull()
  })

  it('names the tallest, and how many more', () => {
    expect(notAskedSummary([C13, BR81])).toBe('81Br +1 not asked')
    expect(notAskedSummary([C13], (label) => `[${label}]`)).toBe('[13C] not asked')
    expect(notAskedSummary([])).toBeNull()
    expect(notAskedSummary(null)).toBeNull()
  })

  it('gives the share of the pattern the found peaks carry', () => {
    const m0 = { sample_peak_id: 'p-1', isotope_label: null }
    // M0 alone, of a bromide's pattern: about half.
    expect(foundPatternShare(record(), [m0])).toBeCloseTo(1 / 2.0382, 6)
    // An asked isotope found on the family's peak counts; one found on a peak
    // the reading does not hold does not.
    const found = { ...C13, state: 'found', peak_id: 'p-2' }
    const elsewhere = { ...BR81, state: 'found', peak_id: 'p-9' }
    const asked = record({ lines: [found, elsewhere], not_asked: [] })
    const child = { sample_peak_id: 'p-2', isotope_label: '13C' }
    expect(foundPatternShare(asked, [m0, child])).toBeCloseTo(1.0654 / 2.0382, 6)
    // An isotope not asked that a row of the family sits on counts.
    expect(foundPatternShare(record(), [m0], [BR81])).toBeCloseTo(1.9728 / 2.0382, 6)
    expect(foundPatternShare(record({ pattern_share_total: 1 }), [m0], [BR81])).toBe(1)
    expect(foundPatternShare(record({ pattern_share_total: undefined }), [m0])).toBeNull()
  })

  it('writes the share as a sentence', () => {
    expect(patternShareText(0.4906)).toBe(
      'The peaks found carry 49.1% of the predicted isotope pattern, M0 included.'
    )
    expect(patternShareText(null)).toBeNull()
  })

  it('finds the isotope not asked that a row sits on, by label or nominal mass', () => {
    expect(notAskedLineOf({ isotope_label: '81Br' }, record(), 258.98)).toBe(BR81)
    expect(
      notAskedLineOf({ isotope_label: 'M+2', sample_peak_mz: 260.9801 }, record(), 258.98227)
    ).toBe(BR81)
    expect(
      notAskedLineOf({ isotope_label: 'M+3', sample_peak_mz: 261.98 }, record(), 258.98227)
    ).toBeNull()
    expect(
      notAskedLineOf({ isotope_label: '81Br' }, record({ not_asked: undefined }), 258.98)
    ).toBeNull()
  })

  // The owner's review: the record lists only isotopes from 0.1% of M0, and
  // counts the rest (`not_asked_left_out`).
  it('reads how many isotopes the record left out of its list', () => {
    expect(notAskedLeftOut(record({ not_asked_left_out: 11 }))).toBe(11)
    expect(notAskedLeftOut(record())).toBe(0)
    expect(notAskedLeftOut(record({ not_asked_left_out: -1 }))).toBe(0)
    expect(notAskedLeftOut(record({ not_asked_left_out: 1.5 }))).toBe(0)
    expect(notAskedLeftOut(null)).toBe(0)
  })

  it('says every isotope was asked only where the record left none out', () => {
    expect(everyIsotopeAsked(record({ not_asked: [] }))).toBe(true)
    expect(everyIsotopeAsked(record({ not_asked: [], not_asked_left_out: 0 }))).toBe(true)
    expect(everyIsotopeAsked(record({ not_asked: [], not_asked_left_out: 4 }))).toBe(false)
    expect(everyIsotopeAsked(record())).toBe(false)
    expect(everyIsotopeAsked(record({ not_asked: undefined }))).toBe(false)
    // A bright peak whose isotopes not asked are all under 0.1% of M0.
    expect(notAskedNote(record({ not_asked: [], not_asked_left_out: 4 }))).toBe(
      "Not asked: any isotope with abundance under 120% of M0. At the M0 peak's measured signal-to-noise of 2.5, such an isotope peak would be under the SNR threshold 3."
    )
  })

  it("counts the isotopes the peak list's floor left as the record does", () => {
    // One listed and two left out of the list, all three left by the floor.
    expect(notAskedNote(record({ not_asked: [C13, O18], under_list_floor: 3 }))).toMatch(
      / 3 more were not asked because the peak list keeps no peak that small near them\.$/
    )
    expect(
      notAskedNote(record({ not_asked: [], not_asked_left_out: 2, under_list_floor: 2 }))
    ).toMatch(/ 2 more were not asked because/)
    expect(notAskedNote(record({ under_list_floor: 0 }))).not.toContain('peak list keeps')
    // A record from before lists none, and says nothing of them.
    expect(notAskedNote(record({ not_asked: undefined, under_list_floor: 2 }))).not.toContain(
      'peak list keeps'
    )
  })

  it('counts the isotopes the record left out under the list', () => {
    const tiny = { line: '2H', predicted_mz: 259.99, predicted_share: 0.0009 }
    expect(listableNotAsked([BR81, tiny, C13], 11)).toEqual({ listed: [C13, BR81], unlisted: 12 })
    expect(listableNotAsked([], 4)).toEqual({ listed: [], unlisted: 4 })
  })

  it('matches a row on an isotope the record left out to none', () => {
    // 13C2 sits at M+2 beside 18O and 81Br, under 0.1% of M0, so the record
    // left it out: matched by nominal mass it would take the 18O entry.
    const leftOut = record({ not_asked: [C13, BR81, O18], not_asked_left_out: 5 })
    const c13x2 = { isotope_label: 'M+2', sample_peak_mz: 260.98898 }
    expect(notAskedLineOf(c13x2, leftOut, 258.98227, '[13C]2')).toBeNull()
    expect(notAskedLineOf(c13x2, leftOut, 258.98227)).toBe(O18)
    // Its own isotopes, in any order of spelling, find the entry.
    expect(notAskedLineOf(c13x2, leftOut, 258.98227, '[18O]')).toBe(O18)
    const both = { line: '13C+81Br', predicted_mz: 261.98358, predicted_share: 0.0637 }
    const withBoth = record({ not_asked: [BR81, both], not_asked_left_out: 5 })
    expect(notAskedLineOf({}, withBoth, 258.98227, '[81Br][13C]')).toBe(both)
    // Where the record left none out, a formula it does not name falls back
    // on the nominal mass, as before.
    const whole = record({ not_asked: [C13, BR81, O18] })
    expect(notAskedLineOf(c13x2, whole, 258.98227, '[13C]2')).toBe(O18)
    // A merged line's label or an offset names no isotopes of its own.
    expect(notAskedLineOf(c13x2, leftOut, 258.98227, '[13C]2/[18O]')).toBe(O18)
    expect(notAskedLineOf(c13x2, leftOut, 258.98227, 'M+2')).toBe(O18)
  })
})
