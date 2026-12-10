// The lines of a monoisotopic row's predicted isotope envelope that its run
// asked the spectrum for, as the tiering pass records them in
// `provenance.predicted_envelope` (peak_assignments/tiering.py, step 3.4e of
// the assignment quality plan): every line the detectability gate says the
// spectrum should show, its predicted m/z and its share of the row's own line,
// and what the spectrum held there - a peak (`found`), nothing (`absent`, which
// holds the row at candidate at most), or nothing it could be read on
// (`untestable`: a taller peak within one peak width, so the line could not
// stand apart from it; only an artifact's peak in its window; or outside the
// m/z range the sample measured, which for a sample that records none is its
// first and last listed peak; or every peak that reads as it is an isotope
// line of another neutral the run committed, `owner_line`, MAS-1518). An
// untestable line refutes nothing.
//
// The inspector lists the lines that were not found under the found ones, and
// the spectrum chart draws them as empty circles. Kept apart from both so the
// two read one record one way.

export const LINE_FOUND = 'found'
export const LINE_ABSENT = 'absent'
export const LINE_UNTESTABLE = 'untestable'
// Why a line is untestable where a taller peak holds its place.
export const UNTESTABLE_NEIGHBOUR = 'neighbour'
// Why a line is untestable where the peak it was found on is another committed
// neutral's isotope line: the record names that neutral (`owner`) and its line
// (`owner_line`).
export const UNTESTABLE_OWNER = 'owner_line'

// A height as a factor of the line's predicted one: 9.9, 12.
const heightFormat = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 2 })

const shareFormat = new Intl.NumberFormat('en-US', {
  style: 'percent',
  maximumFractionDigits: 1
})
// Under 1%, two significant digits: a very bright peak asks for isotopes from a
// share that one decimal would round to 0%.
const smallShareFormat = new Intl.NumberFormat('en-US', {
  style: 'percent',
  maximumSignificantDigits: 2
})

// A share of the row's own line: 10%, 2.5%, 0.03%.
function shareText(share) {
  return (share < 0.01 ? smallShareFormat : shareFormat).format(share)
}

/**
 * Whether a row has a record of the isotopes its run asked for. A record that
 * lists none is one: the run asked, and every isotope was under its gate.
 *
 * @param {object|null} provenance - a monoisotopic row's provenance
 * @returns {boolean}
 */
export function hasEnvelopeRecord(provenance) {
  return Array.isArray(provenance?.predicted_envelope?.lines)
}

/**
 * The lines a row's run asked the spectrum for, in the order it asked them.
 *
 * A row with no record - a run from before the rule, one that read no
 * spectrum, an imported run, an isotopologue - has none, and neither has an
 * entry missing its predicted m/z or share.
 *
 * @param {object|null} provenance - a monoisotopic row's provenance, from the
 *   detail fetch
 * @returns {Array<object>}
 */
export function predictedLines(provenance) {
  const lines = provenance?.predicted_envelope?.lines
  if (!Array.isArray(lines)) return []
  return lines.filter(
    (line) =>
      line &&
      typeof line === 'object' &&
      Number.isFinite(line.predicted_mz) &&
      Number.isFinite(line.predicted_share)
  )
}

/**
 * The asked lines the spectrum did not hold: absent and untestable ones.
 *
 * @param {object|null} provenance
 * @returns {Array<object>}
 */
export function notFoundLines(provenance) {
  return predictedLines(provenance).filter(
    (line) => line.state === LINE_ABSENT || line.state === LINE_UNTESTABLE
  )
}

/**
 * Whose isotope line the peak a line could not be read on is, as the run
 * recorded it: "C6H18O3Si3's 30Si line".
 *
 * @param {object} line - one entry of `notFoundLines`
 * @returns {string|null} null where the line was not read past an owner
 */
export function lineOwnerText(line) {
  if (line?.state !== LINE_UNTESTABLE || line.untestable !== UNTESTABLE_OWNER) return null
  if (!line.owner) return null
  return line.owner_line ? `${line.owner}'s ${line.owner_line} line` : `${line.owner}'s line`
}

/**
 * The words a not-found line is listed with.
 *
 * @param {object} line - one entry of `notFoundLines`
 * @returns {string}
 */
export function notFoundWord(line) {
  return line?.state === LINE_UNTESTABLE ? 'not tested' : 'not found'
}

/**
 * Why the run asked a line: a TOF's M+2 rule, a bromine ion's 81Br line, the line's expected
 * signal-to-noise, or on a peak the file records none for, its share alone.
 */
function askedBecause(line, asksShare) {
  if (line?.tof_m2) return 'On a TOF a bromine or chlorine reading must show its own M+2 isotope.'
  if (line?.bromine_m2) {
    return 'A bromine reading must show its own 81Br isotope, nearly as tall as its M0.'
  }
  if (line?.expected_snr != null) {
    return "The run's detectability gate says the spectrum should show it at this peak's signal-to-noise."
  }
  return Number.isFinite(asksShare)
    ? `The peak has no signal-to-noise, so the run's detectability gate asks for every isotope from ${shareText(asksShare)} of M0.`
    : "The peak has no signal-to-noise, so the run's detectability gate asks for isotopes by their share of M0."
}

/**
 * A not-found line's hover text: what the spectrum held there, and what that
 * did to the row.
 *
 * @param {object} line - one entry of `notFoundLines`
 * @param {object|null} [provenance] - the row's provenance, whose record says
 *   the share the gate asked lines from where the peak has no signal-to-noise
 * @returns {string}
 */
export function notFoundTooltip(line, provenance = null) {
  if (line?.state === LINE_UNTESTABLE) {
    const owner = lineOwnerText(line)
    if (owner) {
      return `Not tested: the peak where it should be is ${owner}, which that reading's own pattern explains, so it is not counted for this one. It refutes nothing.`
    }
    if (line.untestable === UNTESTABLE_NEIGHBOUR) {
      const taller = Number.isFinite(line.height_ratio)
        ? `${heightFormat.format(line.height_ratio)} times its predicted height`
        : 'taller than the line can be'
      return `Not tested: a peak ${taller} sits within one peak width, so the line cannot stand apart from it. It refutes nothing.`
    }
    return line.untestable === 'out_of_range'
      ? 'Not tested: the isotope falls outside the m/z range the run took the spectrum to have measured.'
      : "Not tested: only an artifact's peak sits where the isotope should be, which neither confirms nor refutes it."
  }
  const why = askedBecause(line, provenance?.predicted_envelope?.asks_share)
  // A TOF's M+2 line, or a bromine reading's 81Br line, was asked by its
  // rule, which `why` already gives: its numbers are its share alone.
  const numbers = asksAlways(line)
    ? `Predicted at ${shareText(line.predicted_share)} of M0.`
    : askedNumbers(line, provenance)
  return `Not found: no peak sits within the run's window of this predicted isotope, its match window or half the peak width where that is wider. ${why} ${numbers} It holds the row at candidate at most.`
}

/**
 * The gate a row's run asked its lines at, as its record carries it: the
 * peak's signal-to-noise, the expected signal-to-noise a line is asked from,
 * and the share of the row's own line that comes to (`asks_share`). The record
 * lists the lines asked and nothing of the lines under the gate, so the gate is
 * all the card can say of those.
 *
 * @param {object|null} provenance - a monoisotopic row's provenance
 * @returns {{snr: number|null, detectSnr: number|null, asksShare: number}|null}
 *   null where the run asked nothing, or its record does not say at what
 */
export function envelopeGate(provenance) {
  const record = provenance?.predicted_envelope
  if (!record || typeof record !== 'object' || !Array.isArray(record.lines)) return null
  const asksShare = record.asks_share
  if (!Number.isFinite(asksShare) || asksShare <= 0) return null
  const snr = Number.isFinite(record.snr) ? record.snr : null
  return {
    snr,
    detectSnr: snr != null && Number.isFinite(record.detect_snr) ? record.detect_snr : null,
    asksShare
  }
}

const snrFormat = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 })

/**
 * Why a peak with no signal-to-noise asks for no isotope under its gate. The
 * gate is then a fixed share of M0, the same however tall the peak is, so it
 * says nothing of what the peak can show.
 */
export const NO_SNR_REASON =
  'The file records no signal-to-noise for this peak, so the run asks for isotopes by their share of M0 alone.'

/**
 * Whether a gate comes from the peak's signal-to-noise, and so says what the
 * peak can show.
 *
 * @param {object} gate - the row's `envelopeGate`
 * @returns {boolean}
 */
export function gateHasSnr(gate) {
  return gate.snr != null && gate.detectSnr != null
}

/**
 * What a line has to clear to be asked, as the card names it: the run's
 * signal-to-noise threshold beside the M0's own signal-to-noise, or the share
 * of M0 on a peak the file records no signal-to-noise for.
 *
 * @param {object} gate - the row's `envelopeGate`
 * @returns {string}
 */
export function gateText(gate) {
  return gateHasSnr(gate)
    ? `SNR threshold ${snrFormat.format(gate.detectSnr)} (M0 at ${snrFormat.format(gate.snr)})`
    : `${shareText(gate.asksShare)} of M0`
}

/**
 * Why the run asked one line, in numbers: its predicted share of M0, its
 * expected signal-to-noise and the signal-to-noise lines are asked from, or on
 * a peak with no signal-to-noise the share lines are asked from.
 *
 * @param {object} line - one entry of `predictedLines`
 * @param {object|null} provenance - the row's provenance
 * @returns {string}
 */
export function askedNumbers(line, provenance) {
  const share = `predicted at ${shareText(line.predicted_share)} of M0`
  if (line?.tof_m2)
    return `Asked: ${share}, and on a TOF a bromine or chlorine reading must show its own M+2 isotope.`
  if (line?.bromine_m2)
    return `Asked: ${share}, and a bromine reading must show its own 81Br isotope.`
  const gate = envelopeGate(provenance)
  if (Number.isFinite(line?.expected_snr) && gate?.detectSnr != null) {
    return `Asked: ${share}, expected signal-to-noise ${snrFormat.format(line.expected_snr)}, asked from ${snrFormat.format(gate.detectSnr)}.`
  }
  if (gate) return `Asked: ${share}, asked from ${shareText(gate.asksShare)} of M0.`
  return `Asked: ${share}.`
}

/**
 * What the card says of the isotopes the run did not ask for: every one whose
 * abundance, relative to M0, is under the gate's share, and why. The
 * record does not list them, so they are named by the gate alone.
 *
 * @param {object|null} provenance - the row's provenance
 * @returns {string|null} null where the run asked nothing
 */
export function notAskedNote(provenance) {
  const gate = envelopeGate(provenance)
  if (!gate) return null
  const under = `Not asked: any isotope with abundance under ${shareText(gate.asksShare)} of M0.`
  const tofM2 = underGateNote(predictedLines(provenance), gate)
  if (gateHasSnr(gate)) {
    return `${under} At the M0 peak's measured signal-to-noise of ${snrFormat.format(gate.snr)}, such isotope peak would show under the SNR threshold ${snrFormat.format(gate.detectSnr)}.${tofM2}`
  }
  return `${under} ${NO_SNR_REASON}${tofM2}`
}

/**
 * Whether a rule of its own, not the gate, had the run ask a line: a TOF's
 * M+2 rule (`tof_m2`), or a bromine reading's 81Br line on any instrument
 * (`bromine_m2`).
 *
 * @param {object} line - one entry of `predictedLines`
 * @returns {boolean}
 */
function asksAlways(line) {
  return Boolean(line?.tof_m2 || line?.bromine_m2)
}

/**
 * Whether only a TOF's M+2 rule had the run ask one of the lines: the one line
 * under the gate's share that a record can list. The run marks the M+2
 * (`tof_m2`) where it clears the gate too, and there it is no exception.
 *
 * @param {Array<object>} lines - the row's asked lines (`predictedLines`)
 * @param {object} gate - the row's `envelopeGate`
 * @returns {boolean}
 */
export function tofM2UnderGate(lines, gate) {
  return lines.some((line) => line?.tof_m2 && line.predicted_share < gate.asksShare)
}

/**
 * Whether only the bromine rule had the run ask a line under the gate: a
 * bromine reading's own 81Br line, which the run marks `bromine_m2` only where
 * the gate alone would have left it, so the mark is the whole answer.
 *
 * @param {Array<object>} lines - the row's asked lines (`predictedLines`)
 * @returns {boolean}
 */
export function bromineM2UnderGate(lines) {
  return lines.some((line) => line?.bromine_m2)
}

/**
 * The sentence a note on the isotopes not asked ends with where a rule of its
 * own asked one under the gate, or an empty string.
 *
 * @param {Array<object>} lines - the row's asked lines (`predictedLines`)
 * @param {object} gate - the row's `envelopeGate`
 * @returns {string}
 */
export function underGateNote(lines, gate) {
  if (tofM2UnderGate(lines, gate))
    return " The exception is the reading's own M+2 isotope, which a TOF always asks for."
  if (bromineM2UnderGate(lines))
    return " The exception is a bromine reading's own 81Br isotope, which the run always asks for where the peak list could hold it."
  return ''
}

/**
 * Why a pattern with no line asked has nothing asked, in full: every line is
 * under its gate. The section's folded line is too narrow for it, so it gives
 * this as its hover text.
 *
 * @param {object|null} provenance - the row's provenance
 * @returns {string|null} null where the run asked nothing, or asked some line
 */
export function noneAskedSummary(provenance) {
  const gate = envelopeGate(provenance)
  if (!gate || predictedLines(provenance).length) return null
  return gateHasSnr(gate)
    ? `None asked: every isotope beyond M0 is predicted under what this peak can show, under ${gateText(gate)}`
    : `None asked: every isotope beyond M0 is predicted under ${gateText(gate)}. ${NO_SNR_REASON}`
}

/**
 * The peaks a found line of the record names. The check reads the tallest peak
 * in the line's window. Where the run's matcher takes a nearer one, that is
 * `nearest_peak_id`, and a family's row for the line sits on it.
 *
 * @param {object} line - one found entry of `predictedLines`
 * @returns {Array<string>} the matcher's peak first, then the check's
 */
function linePeaks(line) {
  return [line.nearest_peak_id, line.peak_id].filter((id) => id != null).map(String)
}

/**
 * The asked lines the run found on a peak that is no row of the reading's own
 * family. The run asks only whether a peak lies in a line's window, not whose
 * it is, so the peak can be another reading's, or one no reading holds. A line
 * is the family's where a row of it sits on either peak the record names, or is
 * labelled as the line. So is a line whose record names no peak.
 *
 * @param {object|null} provenance - the M0's provenance
 * @param {Array<object>} family - the family's rows, the M0 included
 * @returns {Array<object>}
 */
export function foundElsewhereLines(provenance, family) {
  const peaks = new Set(family.map((row) => String(row.sample_peak_id)))
  const labels = new Set(family.map((row) => row.isotope_label).filter(Boolean))
  return predictedLines(provenance).filter(
    (line) =>
      line.state === LINE_FOUND &&
      line.peak_id != null &&
      !linePeaks(line).some((id) => peaks.has(id)) &&
      !labels.has(line.line)
  )
}

/**
 * Whether the run asked for the line an isotopologue row sits on: a found
 * line of its record on the row's peak, or of the row's label. The peak the
 * run's matcher takes for a line comes before the one the check read it on.
 *
 * @param {object} row - an isotopologue row of the family
 * @param {object|null} provenance - the M0's provenance
 * @returns {object|null} the record's line, or null where the run did not ask
 *   for it (or asked nothing)
 */
export function askedLineOf(row, provenance) {
  const found = predictedLines(provenance).filter((line) => line.state === LINE_FOUND)
  const peak = String(row?.sample_peak_id)
  return (
    found.find((line) => linePeaks(line)[0] === peak) ??
    found.find((line) => linePeaks(line).includes(peak)) ??
    found.find((line) => row?.isotope_label && line.line === row.isotope_label) ??
    null
  )
}

/**
 * The isotope the run asked for and did not find (or could not test) that an
 * isotopologue row sits on. A person can assign such a peak by hand, under a
 * label of the record's own (`81Br`) or a mass offset (`M+2`). The label
 * matches where it names the record's isotope. Otherwise the entry at the
 * row's nominal mass, the same whole-number offset from the M0, whose
 * predicted m/z is nearest the row's own peak.
 *
 * @param {object} row - an isotopologue row of the family
 * @param {object|null} provenance - the M0's provenance
 * @param {number|null} m0Mz - the M0's peak m/z, which the nominal mass is
 *   counted from
 * @returns {object|null} the record's entry, or null where none matches
 */
export function notFoundLineOf(row, provenance, m0Mz) {
  const missing = notFoundLines(provenance)
  if (!missing.length || !row) return null
  const byLabel = row.isotope_label ? missing.find((line) => line.line === row.isotope_label) : null
  if (byLabel) return byLabel
  const mz = row.sample_peak_mz
  if (!Number.isFinite(mz) || !Number.isFinite(m0Mz)) return null
  const offset = Math.round(mz - m0Mz)
  let nearest = null
  for (const line of missing) {
    if (Math.round(line.predicted_mz - m0Mz) !== offset) continue
    if (!nearest || Math.abs(line.predicted_mz - mz) < Math.abs(nearest.predicted_mz - mz)) {
      nearest = line
    }
  }
  return nearest
}
