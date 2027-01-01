import { norm } from '@/lib/utils'
import { fromSpreadsheet } from '@/lib/table'

/**
 * A neutral formula's identity, however it is written: its element counts in a
 * fixed order, so `C1H4N2O1` and `CH4N2O` are one neutral. A labelled atom
 * (`[15N]`, `^N`) counts as its own symbol. A formula that does not read as
 * one comes back as it was given, so it is never merged with another.
 *
 * @param {string|null|undefined} formula - a neutral formula
 * @returns {string} the identity; empty for no formula
 */
export function neutralKey(formula) {
  const text = typeof formula === 'string' ? formula.trim() : ''
  if (!text) return ''
  const token = /^(\[\d+[A-Z][a-z]?\]|\^?[A-Z][a-z]?)(\d*)/
  const counts = new Map()
  let rest = text
  while (rest) {
    const match = token.exec(rest)
    if (!match) return text
    const [whole, symbol, count] = match
    counts.set(symbol, (counts.get(symbol) ?? 0) + (count ? Number(count) : 1))
    rest = rest.slice(whole.length)
  }
  return [...counts.entries()]
    .filter(([, n]) => n > 0)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([symbol, n]) => `${symbol}${n}`)
    .join(' ')
}

/**
 * Validates chemical formula format
 * Supports standard chemical notation including parentheses and empty parentheses ()
 *
 * @param {string} formula - Chemical formula to validate
 * @returns {boolean} True if valid chemical formula
 *
 * Examples:
 * - "C6H12O6" ✓
 * - "Ca(OH)2" ✓
 * - "(NH4)2SO4" ✓
 * - "()" ✓ (empty parentheses allowed)
 * - "H^NO3" ✓ (custom element denoted by caret)
 * - "invalid123" ✗
 */
export function isValidChemicalFormula(formula) {
  if (!formula) return false
  const normalized = norm(formula)

  // Allow empty parentheses () as valid
  if (normalized === '()') return true

  // Chemical formula regex, allows caret (^) prefix for custom elements (e.g. ^N) and parenthesis groups as part of the formula
  const regex = /^(?:\^?[A-Z][a-z]?\d*|\([^()]+\)\d*)+$/
  return regex.test(normalized)
  // See:
  //   Debugger: https://regex101.com/r/Mbjq8C/1
  //   Inspiration: https://stackoverflow.com/questions/23602175/regex-for-parsing-chemical-formulas#23602425
}

/**
 * A compound's InChIKey for comparing: trimmed and upper-cased, null when it
 * has none.
 *
 * @param {Object} compound
 * @returns {?string}
 */
export function inchikeyOf(compound) {
  const value = compound?.inchikey
  return typeof value === 'string' ? value.trim().toUpperCase() || null : null
}

/**
 * Checks if two compounds are the same: by InChIKey when both carry one, else
 * by CAS number, else by formula. Two compounds whose InChIKeys differ are
 * never the same, whatever their CAS numbers say: the backend matches a
 * created compound to a stored one in this order too. Two such compounds of
 * one CAS number are a contradiction, which `findCasConflict` finds.
 *
 * @param {Object} compound1 - First compound to compare
 * @param {Object} compound2 - Second compound to compare
 * @returns {boolean} True if compounds match
 */
export function isSameCompound(compound1, compound2) {
  if (!compound1?.target_compound_formula?.trim() || !compound2?.target_compound_formula?.trim()) {
    return false
  }

  const key1 = inchikeyOf(compound1)
  const key2 = inchikeyOf(compound2)
  if (key1 && key2) return key1 === key2

  const casMatch =
    compound1.cas_number &&
    compound2.cas_number &&
    norm(compound1.cas_number) === norm(compound2.cas_number)
  if (casMatch) return true

  return (
    norm(compound1.target_compound_formula, true) === norm(compound2.target_compound_formula, true)
  )
}

/**
 * Whether two compounds are isomers the dialog tells apart: one formula, and
 * an InChIKey on each that differs.
 *
 * @param {Object} compound1
 * @param {Object} compound2
 * @returns {boolean}
 */
export function isIsomer(compound1, compound2) {
  const key1 = inchikeyOf(compound1)
  const key2 = inchikeyOf(compound2)
  return (
    !!key1 &&
    !!key2 &&
    key1 !== key2 &&
    !!compound1.target_compound_formula?.trim() &&
    norm(compound1.target_compound_formula, true) === norm(compound2.target_compound_formula, true)
  )
}

/**
 * Finds the compound of a list a search compound is the same as
 * Matches as `isSameCompound` does, by priority over the whole list: an
 * InChIKey match first, then a CAS match, then a formula match, as the
 * backend does when it is sent the compound to create. A keyless compound of
 * the formula earlier in the list does not win over the one that carries the
 * search compound's InChIKey.
 *
 * @param {Array} compoundList - List of existing compounds to search in
 * @param {Object} searchCompound - Compound to search for with properties:
 *   - target_compound_formula: Chemical formula
 *   - cas_number: CAS registry number
 *   - inchikey: InChIKey, optional
 * @returns {Object|null} Existing compound if found, null otherwise
 */
export function findExistingCompound(compoundList, searchCompound) {
  if (!searchCompound?.target_compound_formula?.trim()) return null

  const cas = searchCompound.cas_number && norm(searchCompound.cas_number)
  const key = inchikeyOf(searchCompound)
  const candidates = compoundList.filter((comp) => isSameCompound(comp, searchCompound))
  return (
    (key && candidates.find((comp) => inchikeyOf(comp) === key)) ||
    (cas && candidates.find((comp) => comp.cas_number && norm(comp.cas_number) === cas)) ||
    candidates[0]
  )
}

/**
 * Finds the stored compound a compound with an InChIKey is, as the backend
 * does when it is sent one to create: the compound with that key, else one
 * with no key of the same name and formula, case aside. A keyless compound of
 * the formula under another name may be an isomer, so it is not this one.
 *
 * @param {Array} compoundList - List of existing compounds to search in
 * @param {Object} searchCompound - `target_compound_formula`,
 *   `target_compound_name` and `inchikey`
 * @returns {Object|null} The stored compound, null when it is new or the
 *   search compound has no key
 */
export function findCompoundByKey(compoundList, searchCompound) {
  const key = inchikeyOf(searchCompound)
  if (!key || !searchCompound?.target_compound_formula?.trim()) return null
  const formula = norm(searchCompound.target_compound_formula, true)
  const name = norm(searchCompound.target_compound_name ?? '', true)
  return (
    compoundList.find((comp) => inchikeyOf(comp) === key) ??
    (name
      ? compoundList.find(
          (comp) =>
            !inchikeyOf(comp) &&
            norm(comp.target_compound_formula ?? '', true) === formula &&
            norm(comp.target_compound_name ?? '', true) === name
        )
      : null) ??
    null
  )
}

/**
 * The compound of a list that has a compound's CAS number and another
 * InChIKey. One CAS number names one substance, so the two contradict each
 * other: the backend refuses to create such a compound, naming both.
 *
 * @param {Array} compoundList - Compounds to search, stored or to be created
 * @param {Object} compound - The compound to check
 * @returns {?Object} The contradicting compound, null when there is none
 */
export function findCasConflict(compoundList, compound) {
  const key = inchikeyOf(compound)
  const cas = compound?.cas_number && norm(compound.cas_number)
  if (!key || !cas) return null
  return (
    compoundList.find(
      (other) =>
        other.cas_number &&
        norm(other.cas_number) === cas &&
        inchikeyOf(other) &&
        inchikeyOf(other) !== key
    ) ?? null
  )
}

/**
 * What the dialog says of a compound refused by `findCasConflict`.
 *
 * @param {Object} compound - The compound refused
 * @param {Object} other - The compound of its CAS number and another InChIKey
 * @returns {string}
 */
export function casConflictMessage(compound, other) {
  const label = (c) => c.target_compound_name?.trim() || c.target_compound_formula
  return (
    `'${label(compound)}' has the CAS number ${norm(compound.cas_number)} of ` +
    `'${label(other)}', whose InChIKey ${inchikeyOf(other)} is different: ` +
    'one CAS number names one substance. Correct the CAS number or the InChIKey.'
  )
}

/** The structure identity a target compound may carry, all optional. */
export const IDENTITY_FIELDS = ['inchikey', 'inchi', 'smiles']

const INCHIKEY = /^[A-Z]{14}-[A-Z]{10}-[A-Z]$/

/**
 * A compound's structure identity as the API takes it: each field trimmed, a
 * blank one null. The API refuses an empty string, and an emptied input means
 * "none".
 *
 * @param {Object} source - an object with `inchikey`, `inchi`, `smiles`
 * @returns {{inchikey: ?string, inchi: ?string, smiles: ?string}}
 */
export function compoundIdentity(source) {
  return Object.fromEntries(
    IDENTITY_FIELDS.map((field) => {
      const value = source?.[field]
      return [field, typeof value === 'string' ? value.trim() || null : null]
    })
  )
}

/**
 * The identity fields an edit changes, and only those. An update sends no
 * field it does not change: a field sent empty would clear the stored value,
 * so an edit opened on a record that lacks the identity must not send it.
 *
 * @param {Object} initial - the identity the edit started from
 * @param {Object} edited - the identity as edited
 * @returns {Object} the changed fields, normalised by `compoundIdentity`
 */
export function identityChanges(initial, edited) {
  const before = compoundIdentity(initial)
  const after = compoundIdentity(edited)
  return Object.fromEntries(
    IDENTITY_FIELDS.filter((field) => before[field] !== after[field]).map((field) => [
      field,
      after[field]
    ])
  )
}

/**
 * Whether an InChIKey input can be sent: blank, or shaped like a key
 * (`WQZGKKKJIJFFOK-GASJEMHNSA-N`). The shape is all the API checks too.
 *
 * @param {?string} value
 * @returns {boolean}
 */
export function isValidInchikey(value) {
  const text = typeof value === 'string' ? value.trim() : ''
  return !text || INCHIKEY.test(text)
}

/**
 * Whether an InChI input can be sent: blank, or starting `InChI=`. Whether it
 * describes the compound's formula is the API's to check.
 *
 * @param {?string} value
 * @returns {boolean}
 */
export function isValidInchi(value) {
  const text = typeof value === 'string' ? value.trim() : ''
  return !text || text.startsWith('InChI=')
}

/**
 * The columns of a compound paste of more than one column, in order. A paste
 * of n columns takes the first n; a single column is a formula.
 */
const PASTE_COLUMNS = [
  'target_compound_name',
  'target_compound_formula',
  'cas_number',
  ...IDENTITY_FIELDS
]

/**
 * Parses spreadsheet cells pasted as target compounds.
 *
 * The column layout is inferred from the number of pasted columns:
 * - 1 column:  formula
 * - 2 columns: name, formula
 * - 3 columns: name, formula, CAS number
 * - 4 to 6 columns: the same, then InChIKey, InChI and SMILES in that order
 *
 * A single-column paste may start with a header cell (e.g. "Formula"); it is
 * dropped when it is not a valid formula but the row below it is.
 *
 * @param {string} text - Raw clipboard text (tab-separated cells)
 * @returns {Array<Object>} Parsed compound rows
 */
export function parseCompoundPaste(text) {
  const lines = text.split('\n').filter((line) => line.trim().length)
  const cols = lines[0] ? lines[0].split('\t').length : 0
  const fields = cols === 1 ? ['target_compound_formula'] : PASTE_COLUMNS
  const { rows } = fromSpreadsheet(text, fields)
  if (
    cols === 1 &&
    rows.length > 1 &&
    !isValidChemicalFormula(rows[0].target_compound_formula) &&
    isValidChemicalFormula(rows[1].target_compound_formula)
  ) {
    rows.shift()
  }
  return rows
}

/**
 * Validates compound rows parsed from a spreadsheet paste.
 *
 * Every row needs a formula. Single-column pastes are additionally checked
 * against isValidChemicalFormula, so that pasting a name-only column is
 * rejected instead of imported as bogus formulas. A pasted InChIKey or InChI
 * must have the shape the API takes, so one bad cell is named here rather
 * than failing the whole save.
 *
 * @param {Array<Object>} data - Rows from parseCompoundPaste
 * @returns {{valid: boolean, severity: string, message: string}}
 */
export function validateCompoundPaste(data) {
  if (!data || !Array.isArray(data) || data.length === 0 || !data[0]) {
    return { valid: false, severity: 'error', message: 'No valid data found in paste' }
  }
  const cols = Object.keys(data[0]).length
  if (cols > PASTE_COLUMNS.length) {
    return {
      valid: false,
      severity: 'warn',
      message: `You pasted ${cols} columns but 1 to ${PASTE_COLUMNS.length} are expected`
    }
  }
  if (data.some((row) => !row?.target_compound_formula?.length)) {
    return {
      valid: false,
      severity: 'warn',
      message: 'Some rows are missing a formula, which is required'
    }
  }
  if (cols === 1) {
    const invalid = data.find((row) => !isValidChemicalFormula(row.target_compound_formula))
    if (invalid) {
      return {
        valid: false,
        severity: 'warn',
        message: `'${invalid.target_compound_formula}' is not a valid chemical formula`
      }
    }
  }
  const badInchikey = data.find((row) => !isValidInchikey(row.inchikey))
  if (badInchikey) {
    return {
      valid: false,
      severity: 'warn',
      message: `'${badInchikey.inchikey}' is not an InChIKey (it reads like WQZGKKKJIJFFOK-GASJEMHNSA-N)`
    }
  }
  const badInchi = data.find((row) => !isValidInchi(row.inchi))
  if (badInchi) {
    return {
      valid: false,
      severity: 'warn',
      message: `'${badInchi.inchi}' is not an InChI (it starts with InChI=)`
    }
  }
  return {
    valid: true,
    severity: 'success',
    message: `Pasted ${data.length} compound${data.length === 1 ? '' : 's'}`
  }
}

/**
 * The isotopes each labelled custom element puts in an ion, spelled the way the
 * isotope generator writes them into the ion's isotopologue formulas. The
 * labelled atom is bracketed (`[15N]`); the atom of the reagent's unlabelled
 * remainder is written as the plain element, which is its lightest isotope, and
 * is named `[14N]` here for when a label has to say so.
 *
 * The frontend's one copy of the registry in
 * `mascope_tools/composition/custom_elements.py`, where `^N` - the 15N of a
 * labelled nitrate reagent - is the only entry today. An element added there has
 * to be added here, or its ions are read as unlabelled: the isotopologue tables
 * label the remainder M0, and a search hit committed from the peak inspector is
 * counted from it.
 */
const LABELLED_ELEMENTS = new Map([['^N', { labelled: '[15N]', unlabelled: '[14N]' }]])

/** The isotope a labelled atom has in the unlabelled remainder: `[15N]` -> `[14N]`. */
const UNLABELLED_ISOTOPES = new Map(
  [...LABELLED_ELEMENTS.values()].map(({ labelled, unlabelled }) => [labelled, unlabelled])
)

/**
 * One token of a flat formula: a bracketed isotope (`[15N]`), a caret custom
 * element (`^N`) or a plain element (`C`, `Br`), then its count if it has one.
 * The backend's `parse_formula_tokens` pattern, so both read a formula alike.
 */
const FORMULA_TOKEN = /(\[\d+[A-Z][a-z]?\]|\^?[A-Z][a-z]?)(\d*)/g

/**
 * A flat formula's symbols and their counts. A charge sign is not a token.
 *
 * @param {string} formula a formula without parentheses
 * @returns {Object<string, number>} symbol -> count, in order of first appearance
 */
function formulaTokens(formula) {
  const counts = {}
  for (const [, symbol, count] of formula.matchAll(FORMULA_TOKEN)) {
    counts[symbol] = (counts[symbol] ?? 0) + (count ? Number(count) : 1)
  }
  return counts
}

/**
 * The isotopes an ion carries by design, spelled the way its isotopologue
 * formulas spell them: a labelled reagent's `^N` is `{'[15N]': 1}`, `^N2` is
 * `{'[15N]': 2}`, and an ion without a label carries none. The backend's
 * `labelled_isotopes`.
 *
 * @param {string|null|undefined} ionFormula the ion's formula (`C9H16O7^N-`)
 * @returns {Object<string, number>} labelled isotope -> count
 */
export function labelledIsotopes(ionFormula) {
  const labels = {}
  if (typeof ionFormula !== 'string') return labels
  for (const [symbol, count] of Object.entries(formulaTokens(ionFormula))) {
    const element = LABELLED_ELEMENTS.get(symbol)
    if (element) labels[element.labelled] = (labels[element.labelled] ?? 0) + count
  }
  return labels
}

/**
 * The isotopes an isotopologue formula names, with their counts: its bracketed
 * isotopes, and each labelled custom element as the isotope it stands for.
 *
 * The generator brackets a labelled atom like any substituted isotope
 * (`[15N]C9H16O7-`), but an imported run can write a line in the ion's own
 * notation, caret and all - the M0 of `C10H18O7^N-` as `C10H18O7^N-`. Both spell
 * the same composition, so `^N` counts as `[15N]`, added to any `[15N]` beside
 * it: in a mixed spelling that one is an atom of the analyte's own at 15N.
 *
 * @param {string} formula one isotopologue formula
 * @returns {Object<string, number>} isotope, spelled in brackets -> count
 */
function substitutedIsotopes(formula) {
  const isotopes = {}
  for (const [symbol, count] of Object.entries(formulaTokens(formula))) {
    const isotope = symbol.startsWith('[') ? symbol : LABELLED_ELEMENTS.get(symbol)?.labelled
    if (isotope) isotopes[isotope] = (isotopes[isotope] ?? 0) + count
  }
  return isotopes
}

/**
 * Whether two sets of isotope counts name the same isotopes, each as often.
 *
 * @param {Object<string, number>} a
 * @param {Object<string, number>} b
 * @returns {boolean}
 */
function sameIsotopes(a, b) {
  const isotopes = Object.keys(a)
  return (
    isotopes.length === Object.keys(b).length &&
    isotopes.every((isotope) => a[isotope] === b[isotope])
  )
}

/**
 * Whether an isotopologue formula names the ion's monoisotopic isotopologue.
 *
 * The generator writes a substituted isotope in brackets (`C5[13C]H13O6+`,
 * `[81Br]Br2-`) and the monoisotopic isotopologue - every element at its most
 * abundant isotope - without (`C6H13O6+`, `Br3-`). A labelled reagent's atom is
 * bracketed too, because its isotope is the one the label put there, so the
 * monoisotopic isotopologue of a labelled ion names exactly its labels and
 * nothing else: `[15N]C9H16O7-` for `C9H16O7^N-`. The formula without a bracket
 * is then the reagent's unlabelled remainder, one mass unit below the line the
 * ion is measured by. An imported run may spell that M0 with the ion's own caret
 * element instead (`C10H18O7^N-` for `C10H18O7^N-`), which names the same labels
 * (`substitutedIsotopes`).
 *
 * At a low resolution one line holds several isotopologues, their names joined
 * by "/"; it is the monoisotopic line when any of them is. The rule of the
 * backend's `is_monoisotopic_formula`, which meets only the generator's
 * bracketed spelling.
 *
 * @param {string|null|undefined} formula an isotopologue formula
 * @param {Object<string, number>} [labels] the ion's labelled isotopes
 *   (`labelledIsotopes`); none for an ion without a label
 * @returns {boolean}
 */
export const isMonoisotopicFormula = (formula, labels = {}) =>
  typeof formula === 'string' &&
  formula.length > 0 &&
  formula.split('/').some((name) => sameIsotopes(substitutedIsotopes(name), labels))

/**
 * The monoisotopic isotopologue among an ion's isotope rows: the M0 an isotope
 * table reads first and every offset label counts from - which for a bromine- or
 * chlorine-rich ion is the lightest line of the cluster, not the tallest, and for
 * a labelled ion is the labelled line, not the unlabelled remainder below it.
 *
 * For the 15N-nitrate ion `C9H16O7^N-` that is `[15N]C9H16O7-` at 251.0903, and
 * the lightest row, `C9H16NO7-` at 250.0932, is the reagent's unlabelled
 * remainder at about 2% of it.
 *
 * The lightest row stands in when no formula carries the marker that tells the
 * lines apart, and is the same row wherever an element's most abundant isotope is
 * also its lightest - so an unlabelled ion keeps the lightest line.
 *
 * The backend's `monoisotopic_row` resolves it the same way but for one
 * spelling, the one `isMonoisotopicFormula` reads more widely than its backend
 * counterpart: a line written in the ion's own caret notation (`C10H18O7^N-` for
 * `C10H18O7^N-`), which an imported run may write, is the M0 here, while the
 * backend counts bracketed isotopes alone and reads it as the unlabelled
 * remainder, leaving no line to qualify and the lightest one to stand in. Where
 * a run wrote its M0 that way, this picks the ion's own line and the rows that
 * run stored count from the line below it. Sending the flag from the endpoint
 * that already knows it would retire this second implementation and the drift
 * with it.
 *
 * @param {Array<Object>} isotopes an ion's isotope rows, each carrying
 *   `target_isotope_formula` and `mz`; not sorted in place
 * @param {string|null|undefined} [ionFormula] the ion's formula, which names its
 *   labels (`C9H16O7^N-`); without one, the pattern is read as an unlabelled ion's
 * @returns {Object|undefined} the monoisotopic row, the lightest one, or
 *   undefined when there are no rows
 */
export function monoisotopicIsotope(isotopes, ionFormula) {
  // Copied before sorting: the caller's array is the one a table renders from.
  // `mz` may be a formatted string, which subtraction reads as the number it
  // spells.
  const ordered = [...(isotopes ?? [])].sort((a, b) => (a?.mz ?? 0) - (b?.mz ?? 0))
  const labels = labelledIsotopes(ionFormula)
  return (
    ordered.find((row) => isMonoisotopicFormula(row?.target_isotope_formula, labels)) ?? ordered[0]
  )
}

/**
 * A key that sorts bracketed isotopes into the Hill order the generator writes
 * them in (`[13C][15N]C8H16O7-`): carbon first, then hydrogen, then the rest
 * alphabetically. Without carbon, Hill sorts hydrogen alphabetically as well,
 * which still puts it before nitrogen - the only element this places today.
 *
 * @param {string} isotope a bracketed isotope (`[14N]`)
 * @returns {string}
 */
function hillKey(isotope) {
  const element = isotope.match(/[A-Z][a-z]?/)[0]
  return element === 'C' ? '0' : element === 'H' ? '1' : `2${element}`
}

/**
 * How one isotopologue differs from its ion's monoisotopic isotopologue, in
 * bracketed isotopes: each isotope it carries beyond the ion's labels (`[13C]`),
 * and each labelled atom it carries at its unlabelled isotope instead (`[14N]`),
 * in the order the generator would write them. Empty for the monoisotopic
 * isotopologue itself.
 *
 * @param {string} name one isotopologue formula, not a "/"-joined line
 * @param {Object<string, number>} labels the ion's labelled isotopes
 * @returns {string}
 */
function substitutionOf(name, labels) {
  const substituted = substitutedIsotopes(name)
  const tokens = Object.entries(substituted)
    .map(([isotope, count]) => [isotope, count - (labels[isotope] ?? 0)])
    .filter(([, count]) => count > 0)
  for (const [label, count] of Object.entries(labels)) {
    const missing = count - (substituted[label] ?? 0)
    if (missing <= 0) continue
    const isotope = UNLABELLED_ISOTOPES.get(label)
    const after = tokens.findIndex(([other]) => hillKey(other) > hillKey(isotope))
    tokens.splice(after === -1 ? tokens.length : after, 0, [isotope, missing])
  }
  return tokens.map(([isotope, count]) => (count > 1 ? `${isotope}${count}` : isotope)).join('')
}

/**
 * The compact label of an isotopologue in its ion's pattern: "M0" for the
 * monoisotopic isotopologue, and otherwise how it differs from that one, in
 * bracketed isotopes with their counts.
 *
 * The difference is counted from the M0 rather than read off the brackets,
 * because a labelled ion's M0 is bracketed itself (`isMonoisotopicFormula`).
 * For the 15N-nitrate ion `C9H16O7^N-` the M0 is `[15N]C9H16O7-`, its 13C line
 * `[13C][15N]C8H16O7-` reads "[13C]", and the reagent's unlabelled remainder
 * `C9H16NO7-`, one mass unit below the M0, reads "[14N]": its labelled atom is
 * at 14N. An ion without a label has nothing to subtract, so its labels are its
 * brackets, and the formula without one is its M0.
 *
 * A low-resolution line that merges several isotopologues is "M0" when any of
 * them is, and otherwise each one's label joined by "/".
 *
 * @param {string|null|undefined} formula an isotopologue formula, or a line's
 *   "/"-joined formulas
 * @param {string|null|undefined} [ionFormula] the ion's formula, which names its
 *   labels (`C9H16O7^N-`); without one, the formula is read as an unlabelled ion's
 * @returns {string} the label, or an empty string for no formula
 *
 * Examples:
 * - "C3H6O3" -> "M0" (no isotopes)
 * - "[13C]C2H6O3" -> "[13C]"
 * - "[13C]C2[2H]H5O3" -> "[13C][2H]"
 * - "[13C]2CH6O3" -> "[13C]2"
 * - "[13C]C2H6O3/C3H6[18O]O2" -> "[13C]/[18O]"
 * - "[15N]C9H16O7-" of "C9H16O7^N-" -> "M0"
 * - "C9H16NO7-" of "C9H16O7^N-" -> "[14N]"
 * - "[15N]HNO6-" of "HO6^N2-" -> "[14N]"
 * - "C10H18O7^N-" of "C10H18O7^N-" -> "M0" (the label in caret spelling)
 * - "[13C]C9H18O7^N-" of "C10H18O7^N-" -> "[13C]"
 */
export function formatIsotopeFormula(formula, ionFormula) {
  if (!formula) return ''
  const labels = labelledIsotopes(ionFormula)
  if (isMonoisotopicFormula(formula, labels)) return 'M0'
  return formula
    .split('/')
    .map((name) => substitutionOf(name, labels))
    .join('/')
}

/**
 * The ion an isotope row's label is counted from (see formatIsotopeFormula),
 * the first of:
 * - the main peak's ion, where the row has a main peak other than itself;
 * - the row's own ion, where it is not the row's isotope formula;
 * - the row's formula joined to its mechanism's notation, where the caller
 *   knows the notation: the notation carries a labelled reagent's atom
 *   (`[M+^NO3]-`), as `memberIsotope` in `ledger/groups.js` reads it;
 * - the row's own ion.
 *
 * An isotope peak assigned by hand stores its isotope formula as its ion
 * (`[13C][15N]C8H16O7-`), which names no label: counted from it, the 13C line
 * of the 15N-nitrate ion `C9H16O7^N-` would read "[13C][15N]", and its
 * unlabelled remainder "M0". A run's row stores the monoisotopic ion, which
 * its main peak's ion is too, so it reads as before.
 *
 * @param {Object|null|undefined} row the isotope row (`isotope_formula`,
 *   `ion_formula`, `assigned_formula`)
 * @param {Object|null|undefined} [m0] the row's main peak, if any; the row
 *   itself where it heads its own family counts as none
 * @param {string|null|undefined} [notation] the row's mechanism's notation
 *   (`[M+^NO3]-`)
 * @returns {string|null} the ion formula, or null where nothing names one
 */
export function isotopeLabelIon(row, m0, notation) {
  const own = row?.ion_formula ?? null
  const noMain =
    !m0 ||
    m0 === row ||
    (m0.peak_assignment_id != null && m0.peak_assignment_id === row?.peak_assignment_id)
  if (!noMain && m0.ion_formula) return m0.ion_formula
  if (own && own !== row?.isotope_formula) return own
  if (notation && row?.assigned_formula) return `${row.assigned_formula}${notation}`
  return own
}

// One heavy isotope in a line label, as the isotope prediction writes it: mass
// number, element, count ("81Br2").
const LABEL_PART = /^(\d+)([A-Z][a-z]?)(\d*)$/

/**
 * A line's isotope label in the bracket spelling a line's isotope formula reads
 * in (see formatIsotopeFormula).
 *
 * A reagent ion's lines are labelled by the envelope prediction itself, which
 * names the heavy isotopes bare and joins several with "+" ("81Br", "81Br2",
 * "81Br+18O"); an analyte's isotopologue beside it reads "[13C]". Spelled the
 * same way, the two families read alike. Any other label - an offset such as
 * "M+1", or "M0" - is returned as it is.
 *
 * @param {string|null|undefined} label the line's isotope label
 * @returns {string} the label in bracket spelling, or an empty string for none
 *
 * Examples:
 * - "81Br" -> "[81Br]"
 * - "81Br2" -> "[81Br]2"
 * - "81Br+18O" -> "[81Br][18O]"
 * - "M+1" -> "M+1"
 */
export function formatIsotopeLabel(label) {
  if (!label) return ''
  const parts = String(label).split('+')
  const matches = parts.map((part) => LABEL_PART.exec(part))
  if (matches.some((match) => !match)) return String(label)
  return matches.map(([, mass, element, count]) => `[${mass}${element}]${count}`).join('')
}
