/**
 * *Open match* on a target row of the ledger: the one way into the legacy
 * Match view, its match-parameter drawer and *Rate Match*, in the
 * chemistry-first main area (MAS-713, decided in MAS-1772). It stays until
 * the drawer and *Rate Match* have a home in the assignment layout (MAS-1114),
 * and goes with the Match view (MAS-1115).
 *
 * A legacy match is one ion in one sample, read as a collection's. These are
 * the pure parts: which ion a row names in the sample the match opens on, and
 * what the entry offers. The store that looks up the collections and opens
 * the match is lib/panes/PaneBrowserMatch/stores/openMatch.js.
 */

import { matchCollectionOf } from '@/lib/matchCollections'

import { SCOPE_BATCH } from './scope.js'

export const OPEN_MATCH_LABEL = 'Open match'
export const OPEN_MATCH_ICON = 'pi ph ph-seal-question'

/** Why the entry is off, as its tooltip says it. */
export const OPEN_MATCH_WHY = Object.freeze({
  noSample: 'Pick a sample in the strip first: a match is read in one sample',
  noIon: 'The focused sample has no row of this target: pick a sample that has one',
  pending: 'Looking for the target collection that holds the ion',
  failed: 'Could not look up which target collection holds the ion: try again',
  noCollection: "No match to open: no target collection of this batch holds the row's ion"
})

/**
 * The target ion a batch peak reads in one sample: that sample's own row of
 * the batch peak's consensus, the formula (or, where the batch names an ion
 * and no formula, the ion) through the same ionization mechanism, where a
 * target names the row.
 *
 * A batch peak's record names its target compound only by what the compound
 * declares (mascope#4195), and a legacy match needs the target ion, which the
 * sample's rows carry. A target ion is one compound through one mechanism, so
 * every row of the species that names one names the same.
 *
 * @param {Object|null} row the batch ledger's row: `consensus_formula`,
 *   `consensus_ion_formula`, `ionization_mechanism_id`
 * @param {Object[]|null|undefined} assignments the sample's ledger rows
 * @returns {string|null} the target ion, or null where the sample has no row
 *   of the batch peak that a target names
 */
export function batchPeakIonIn(row, assignments) {
  if (!row) return null
  const formula = row.consensus_formula || null
  const ion = formula ? null : row.consensus_ion_formula || null
  if (!formula && !ion) return null
  const match = (assignments ?? []).find(
    (assignment) =>
      assignment?.target_ion_id != null &&
      assignment.ionization_mechanism_id === row.ionization_mechanism_id &&
      (formula ? assignment.assigned_formula === formula : assignment.ion_formula === ion)
  )
  return match?.target_ion_id ?? null
}

/**
 * What *Open match* offers for a row: null for no entry at all, else the
 * entry, on or off, and why.
 *
 * - A row no target names has no entry.
 * - With no sample to read the match in (the batch scope with none focused in
 *   the strip) it is off and says so.
 * - A row whose ion the sample cannot name has none in the sample scope, and
 *   is off in the batch scope, where another sample may name it.
 * - While the collections that hold the ion are looked up, or after the look
 *   up failed, it is off.
 * - A target row whose ion is in no collection of the batch has no entry.
 * - Otherwise it opens the match in the collection the peak browser's rule
 *   picks (lib/matchCollections.js): the focused one where it holds the ion,
 *   else the first that does.
 *
 * @param {Object} state
 * @param {'sample'|'batch'} state.scope the ledger's scope
 * @param {boolean} state.target whether a target compound names the row
 * @param {string|null} state.sampleId the sample the match opens on
 * @param {string|null} state.ionId the row's target ion in that sample
 * @param {string[]|null|Error|undefined} state.held the collections that
 *   hold the ion: undefined before the look up, null during it, an Error
 *   where it failed
 * @param {string|null} [state.focusedCollectionId] the focused collection
 * @returns {null|{disabled: boolean, pending?: boolean, why?: string,
 *   sampleId?: string, ionId?: string, collectionId?: string}}
 */
export function openMatchEntry({ scope, target, sampleId, ionId, held, focusedCollectionId }) {
  if (!target) return null
  if (!sampleId) return { disabled: true, why: OPEN_MATCH_WHY.noSample }
  if (!ionId) return scope === SCOPE_BATCH ? { disabled: true, why: OPEN_MATCH_WHY.noIon } : null
  if (held instanceof Error) return { disabled: true, why: OPEN_MATCH_WHY.failed }
  if (!Array.isArray(held)) return { disabled: true, pending: true, why: OPEN_MATCH_WHY.pending }
  const collectionId = matchCollectionOf(held, focusedCollectionId)
  if (!collectionId) return null
  return { disabled: false, sampleId, ionId, collectionId }
}
