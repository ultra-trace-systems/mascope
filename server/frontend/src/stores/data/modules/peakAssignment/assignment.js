import { computed, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { api } from '@/api'
import { useData } from '@/lib/store'
import { peakAssignmentEnabled } from '@/lib/features'
import { isIsotopeLine } from '@/lib/isotopeLines'

import { useSample } from '../sample'
import { usePeakAssignmentRun } from './run'
import { createComputedLoader, createDetailLoader } from './detail'

// Page size requested per call. A run has one row per detected peak, so a large
// sample runs to tens of thousands of rows; the endpoint pages them.
const PAGE_SIZE = 1000

// Hard stop on the paging loop. At PAGE_SIZE rows a page this covers any real
// run, and it guarantees termination whatever the server does with the params.
const MAX_PAGES = 200

/**
 * Fetch one page of assignments.
 *
 * Pages are slim ledger rows: the endpoint drops the `alternatives` /
 * `provenance` JSON (inspector-only detail, fetched per assignment on peak
 * selection via `loadDetail`).
 *
 * Deliberately bypasses the shared `read` handler, which unwraps the envelope
 * to its `data` array and so hides the `total` this loop needs to know when it
 * has the whole run.
 */
async function fetchAssignmentPage(sampleItemId, params) {
  const response = await api.http.get(`/peak-assignments/sample/${sampleItemId}`, {
    params,
    type: 'load_peak_assignments'
  })
  const body = response?.data ?? {}
  return { rows: body.data ?? [], total: body.total ?? null }
}

/**
 * Load every assignment of a run, page by page.
 *
 * Tolerates both response shapes: an unpaginated one (no `total`, the first
 * response is the whole run) and a paginated one. Pages advance by the number
 * of rows actually received rather than by the requested limit, so a server
 * that caps the page size lower than PAGE_SIZE still yields the full run, and
 * a page that repeats rows already seen (a server ignoring `offset`) ends the
 * loop instead of duplicating them.
 */
async function loadAssignments(sampleItemId, runId) {
  const rows = []
  const seen = new Set()
  let offset = 0

  for (let page = 0; page < MAX_PAGES; page++) {
    const { rows: received, total } = await fetchAssignmentPage(sampleItemId, {
      peak_assignment_run_id: runId,
      limit: PAGE_SIZE,
      offset
    })

    const fresh = received.filter((record) => !seen.has(String(record.sample_peak_id)))
    for (const record of fresh) seen.add(String(record.sample_peak_id))
    rows.push(...fresh)

    if (total == null) break
    if (received.length === 0 || fresh.length === 0 || rows.length >= total) break
    offset += received.length
  }

  return rows
}

/**
 * The M0 of a row's isotopologue family - the row itself unless it is a
 * line of another row's pattern (see isIsotopeLine), in which case its owner.
 *
 * The M0 is what the whole family is *about*: an M+1 peak is not a separate
 * finding, it is the same compound seen through one heavy atom. Anything that
 * judges or labels a compound therefore anchors on the M0 rather than on
 * whichever family member happens to be focused.
 *
 * An isotopologue with no resolvable owner is its own anchor. This is ordinary, not
 * corruption: the engine leaves `owner_peak_assignment_id` null when the ion's
 * M0 peak was won by a different ion in that run, so the isotopologue is a real row
 * whose family simply has no M0 in the ledger. Returning null would make callers
 * treat it as no row at all - no badge, nothing to verify - which is a worse
 * answer than letting it stand for itself.
 *
 * @param {Object} assignment a ledger row, or null
 * @param {Map} byId peak_assignment_id -> row, for the loaded run
 * @returns {Object|null} the family's M0, the row itself when it has no owner in
 *   the ledger, or null when there is no row
 */
export function familyM0(assignment, byId) {
  if (!assignment) return null
  if (!isIsotopeLine(assignment)) return assignment
  return byId?.get(assignment.owner_peak_assignment_id) ?? assignment
}

/**
 * The lines of each row's isotope pattern - an analyte's M+1, M+2 ..., a source
 * ion's heavier lines (see isIsotopeLine) - grouped by their owner's
 * peak_assignment_id, in the order the ledger holds them.
 *
 * @param {Array<Object>} records the run's ledger rows
 * @returns {Map<string, Array<Object>>} owner id -> its lines
 */
export function linesByOwner(records) {
  const map = new Map()
  for (const record of records ?? []) {
    if (isIsotopeLine(record) && record.owner_peak_assignment_id != null) {
      const siblings = map.get(record.owner_peak_assignment_id) ?? []
      siblings.push(record)
      map.set(record.owner_peak_assignment_id, siblings)
    }
  }
  return map
}

/**
 * The ledger's tier histogram: one count per tier, and one per role that
 * accounts for a peak without a formula.
 *
 * iso_child isotopologues are folded into their M0 and NOT counted, so the tiers
 * count assigned formulas (and unassigned peaks), not every isotopologue peak.
 * One with no owner folds under nothing and stands as a row of its own
 * (isIsotopeLine), so it is counted under its tier as the row the ledger shows. A
 * reagent or artifact peak is counted under its role, each apart from the other
 * and from every tier: the engine writes those rows at tier `unassigned`, and
 * counting them there would put the source's own brightest ions among the peaks
 * nothing explained. A reagent ion's isotope lines carry the reagent role and
 * are counted with it: a role counts the peaks the source accounts for, though
 * the ledger folds the lines under their ion as it folds an analyte's.
 *
 * @param {Array<Object>} records the run's ledger rows
 * @returns {Object<string, number>} counts by tier and by role
 */
export function tierHistogram(records) {
  const counts = {
    assigned: 0,
    candidate: 0,
    below_assignability: 0,
    unassigned: 0,
    reagent: 0,
    artifact: 0
  }
  for (const record of records ?? []) {
    if (record.role === 'iso_child' && isIsotopeLine(record)) continue
    if (record.role === 'reagent' || record.role === 'artifact') {
      counts[record.role] += 1
    } else {
      counts[record.tier] = (counts[record.tier] ?? 0) + 1
    }
  }
  return counts
}

/**
 * The tier histogram of the rows a target compound names (`target_compound_id`):
 * what the ledger's tier chips count while its Targets chip is on (MAS-713).
 * Counted as `tierHistogram` counts, an isotopologue line with its compound.
 *
 * @param {Array<Object>} records the run's ledger rows
 * @returns {Object<string, number>} counts by tier and by role
 */
export function targetTierHistogram(records) {
  return tierHistogram((records ?? []).filter((record) => record.target_compound_id != null))
}

// Peak ASSIGNMENTS for the focused sample + focused run.
//
// One row per observed peak, keyed by sample_peak_id (unique within a run and
// the join key back to the peak list). Exposes byPeakId (consumed by the peak
// ledger and the annotated spectrum) and a tier histogram. See
// docs/dev/peak_assignment_frontend.md.
/**
 * One of a batch peak's identities measured on a sample's member before "use
 * this" pins it (design note step 3.4c): the fit, the lines, the plausibility
 * and the tier the pin would write there, beside what the member reads now.
 * Nothing is written on the server.
 *
 * @param {{sample_batch_id: string, sample_item_id: string, batch_peak_id: string, candidate: number}} request
 * @returns {Promise<object|null>} The one measurement entry.
 */
export async function fetchCandidateMeasure(request) {
  const response = await api.http.get(
    `/batch-peaks/batch/${request.sample_batch_id}/measure-candidate`,
    {
      params: {
        batch_peak_id: request.batch_peak_id,
        candidate: request.candidate,
        sample_item_id: request.sample_item_id
      },
      type: 'measure_batch_peak_candidate'
    }
  )
  return response?.data?.data?.[0] ?? null
}

/** The cache key of a derived row's alternative `candidate`; null for none. */
export const candidateMeasureKey = (row, candidate) =>
  row?.peak_assignment_id != null && candidate != null
    ? `${row.peak_assignment_id}#${candidate}`
    : null

export const usePeakAssignment = defineStore('app.data.peakAssignment', () => {
  const name = 'peak_assignment'
  const key = 'sample_peak_id'

  const data = useData(
    name,
    ({ sample_item_id, peak_assignment_run_id }) => {
      if (!sample_item_id || !peak_assignment_run_id) return []
      return loadAssignments(sample_item_id, peak_assignment_run_id)
    },
    {
      key,
      deps: () => {
        // The feature is opt-in and this store is instantiated by useData()
        // regardless, so with the flag off report the dependency unmet: the
        // loader skips the request and nothing here reaches the API.
        if (!peakAssignmentEnabled) {
          return { sample_item_id: null, peak_assignment_run_id: null }
        }
        const sample_item_id = useSample().focusedId
        const run = usePeakAssignmentRun().focused
        // Guard against a stale run from the previously focused sample: only
        // fetch with a run id that belongs to the current sample. On a sample
        // switch the run store briefly still holds the old sample's run; using
        // it would 404. Null here (skip the fetch) until the run store
        // re-focuses this sample's latest run, then deps update and we load.
        // An import still assembling is offered in the run selector but its
        // ledger is not servable - the read refuses it, since the rows staged
        // so far are real while the set is not. Skip the fetch rather than
        // let the panel ask for rows the server will not give.
        const servable = run && run.status !== 'importing'
        const peak_assignment_run_id =
          servable && run.sample_item_id === sample_item_id ? run.peak_assignment_run_id : null
        return { sample_item_id, peak_assignment_run_id }
      },
      selection: true
    }
  )

  // Per-assignment detail (alternatives + provenance), fetched lazily when the
  // inspector focuses a peak; the ledger rows above are the slim projection.
  const detail = createDetailLoader(async (assignment) => {
    const response = await api.http.get(
      `/peak-assignments/sample/${assignment.sample_item_id}` +
        `/assignment/${assignment.peak_assignment_id}`,
      { type: 'load_peak_assignment_detail' }
    )
    return response?.data?.data?.[0] ?? null
  })

  // Scores for the untargeted finder's formula-only alternatives, measured
  // against the row's own peak when the inspector asks. Kept out of the detail
  // fetch on purpose: that one is a database read behind every peak click,
  // while this loads peaks and builds isotope envelopes, and most rows have no
  // such alternatives to spend it on. Never persisted - the run records what
  // the engine did, and this measurement is not something it did.
  const altScores = createComputedLoader(async (assignment) => {
    const response = await api.http.get(
      `/peak-assignments/sample/${assignment.sample_item_id}` +
        `/assignment/${assignment.peak_assignment_id}/alternative-scores`,
      { type: 'load_alternative_scores' }
    )
    return response?.data?.data ?? []
  })

  // The numbers a run would have stored, measured on demand for a derived row:
  // a member of the batch ledger carries its fit and its tier but not the m/z
  // and abundance errors of its isotopologues, nor the plausibility and
  // evidence behind the tier - a run computes those, and no run ran. The
  // inspector asks for them when it shows such a row, through the family's
  // M0. As with the alternative scores, session data the ledger never stores.
  const evidence = createComputedLoader(async (assignment) => {
    const response = await api.http.get(
      `/peak-assignments/sample/${assignment.sample_item_id}` +
        `/assignment/${assignment.peak_assignment_id}/evidence`,
      { type: 'load_derived_evidence' }
    )
    return response?.data?.data?.[0] ?? null
  })

  // One of a batch peak's identities measured on this sample's member before
  // "use this" pins it batch-wide (step 3.4c), keyed by `candidateMeasureKey`
  // so one derived row's alternatives are cached one by one. Session data, as
  // above.
  const candidateMeasure = createComputedLoader(fetchCandidateMeasure)
  const loadCandidateMeasure = (sampleBatchId, row, candidate) =>
    candidateMeasure.load({
      peak_assignment_id: candidateMeasureKey(row, candidate),
      sample_batch_id: sampleBatchId,
      sample_item_id: row.sample_item_id,
      batch_peak_id: row.batch_peak_id,
      candidate
    })

  // A reload (sample/run switch, re-run) replaces the rows and their
  // assignment ids, so any cached detail is stale with them - and so are the
  // scores, which are keyed on the same ids and measured against the
  // alternatives an override may have just rewritten.
  watch(data.list, () => {
    detail.clear()
    altScores.clear()
    evidence.clear()
    // A pin re-points members and rewrites the registry, so what an identity
    // measured before it is stale with the rows.
    candidateMeasure.clear()
  })

  // Run metadata for the current view. The shared `read` handler unwraps the
  // response to its `data` field, dropping the {run, data} envelope's `run`, so
  // we take run metadata from the run store instead of the assignments call.
  const run = computed(() => usePeakAssignmentRun().focused)

  // Peak-join map keyed by String(sample_peak_id): the peak list keys peaks by
  // `peak_id`, which the engine stringifies into `sample_peak_id`. Consumed by
  // ChartSampleSpectrum (tier coloring) and the peak inspector.
  const byPeakId = computed(() => {
    const map = new Map()
    for (const record of data.list.value) {
      map.set(String(record.sample_peak_id), record)
    }
    return map
  })

  // Look up the assignment for a peak by its peak_id.
  const forPeak = (peakId) => (peakId == null ? null : (byPeakId.value.get(String(peakId)) ?? null))

  // Map peak_assignment_id -> record, for owner/child lookups.
  const byId = computed(() => {
    const map = new Map()
    for (const record of data.list.value) map.set(record.peak_assignment_id, record)
    return map
  })

  const childrenByOwner = computed(() => linesByOwner(data.list.value))

  // Isotopologue children of an M0 assignment (by its peak_assignment_id).
  const childrenOf = (peakAssignmentId) =>
    peakAssignmentId == null ? [] : (childrenByOwner.value.get(peakAssignmentId) ?? [])

  // The M0 any row belongs to (see familyM0). The anchor a family-scoped
  // judgment is read from and written against - consumed by the verification
  // store and by both surfaces that show a verdict.
  const m0Of = (assignment) => familyM0(assignment, byId.value)

  // The full isotopologue family (M0 + its children), ordered by m/z, for any
  // member of the family. Consumed by the peak inspector.
  const familyOf = (assignment) => {
    const m0 = m0Of(assignment)
    if (!m0) return []
    return [m0, ...childrenOf(m0.peak_assignment_id)].sort(
      (a, b) => a.sample_peak_mz - b.sample_peak_mz
    )
  }

  // Commit a different composition for one peak by hand: `promote_alternative`
  // for a runner-up the inspector is showing, `set_assignment` for a formula
  // the user found by re-searching the peak.
  //
  // NOT redirected to the family M0, unlike a verification. A verdict is about
  // the compound, so it belongs on the M0 whichever member is in view; an
  // override is about THIS row's candidate list, and promoting an index against
  // a different row's list would commit whatever happened to sit there.
  //
  // Reloads the run rather than patching the row from the response: an override
  // also demotes the isotopologues of the M0 the row stops being (its formula or
  // adduct replaced, or the row assigned as one of its own isotopes), and the ledger,
  // the spectrum colouring and the tier histogram all read the one list. The reload
  // clears the detail cache with it (see the watch above), so the inspector
  // re-fetches the alternatives the override rewrote.
  //
  // Once the reload is in, the row the click wrote is announced as `written`,
  // for the ledger to show it: open the family it folds into, keep it in view,
  // and say which filter hides it when one does (PaneBrowserAssignment.vue).
  // Every hand edit of a sample's row comes through here, the formula search's
  // and the card's Use alike, so the ledger hears of each one.
  const written = ref(null)
  let writes = 0
  async function curate(peakAssignmentId, action) {
    const sample_item_id = useSample().focusedId
    if (!sample_item_id || !peakAssignmentId) return null
    await api.http.patch(
      `/peak-assignments/sample/${sample_item_id}/assignment/${peakAssignmentId}`,
      action,
      { use: 'update', type: 'curate_assignment' }
    )
    // As in verification.verify(): sync() records a failed refetch instead of
    // rejecting, and the caller treats a resolved curate() as "saved and
    // visible" - so re-raise this load's own outcome rather than reading the
    // store-wide error ref, which belongs to whichever sync wrote it last.
    const outcome = await data.load('curation')
    if (outcome.error) throw outcome.error
    const row = byId.value.get(peakAssignmentId) ?? null
    // A fresh object each time, so the same row written twice is announced
    // twice. The sample goes with it: a ledger showing another sample by the
    // time the reload lands has nothing of it to show.
    if (row) written.value = { sampleItemId: sample_item_id, row, seq: ++writes }
    return row
  }

  // Confidence-tier histogram for the run summary (see tierHistogram).
  const tierCounts = computed(() => tierHistogram(data.list.value))
  // The same over the rows a target compound names (see targetTierHistogram).
  const targetTierCounts = computed(() => targetTierHistogram(data.list.value))

  return {
    ...data,
    run,
    byPeakId,
    forPeak,
    byId,
    childrenOf,
    m0Of,
    familyOf,
    curate,
    written: computed(() => written.value),
    tierCounts,
    targetTierCounts,
    detailOf: detail.detailOf,
    loadDetail: detail.loadDetail,
    altScoresOf: altScores.resultOf,
    altScoresPending: altScores.pendingFor,
    loadAltScores: altScores.load,
    evidenceOf: evidence.resultOf,
    evidencePending: evidence.pendingFor,
    loadEvidence: evidence.load,
    candidateMeasureKey,
    candidateMeasureOf: candidateMeasure.resultOf,
    candidateMeasurePending: candidateMeasure.pendingFor,
    loadCandidateMeasure
  }
})
