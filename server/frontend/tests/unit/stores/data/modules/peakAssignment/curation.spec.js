import { describe, it, expect, beforeEach, vi } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The manual-curation write on the assignment store: it commits a different
// composition for one peak and then reloads the run, because an override also
// rewrites rows the caller never named (the isotopologues of the formula it
// replaced) and every surface reads the one list.
//
// The rule this file exists to pin is the one that differs from its neighbour:
// a verdict is redirected to the family M0, and an override is NOT. An
// alternative is identified by its position in ONE row's candidate list, so
// re-pointing the write at a different row would commit whatever happens to sit
// at that index there.

const patch = vi.fn()
const get = vi.fn()

vi.mock('@/api', () => ({
  api: {
    http: {
      patch: (...args) => patch(...args),
      get: (...args) => get(...args),
      post: vi.fn()
    },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))

vi.mock('@/stores/data/modules/sample', () => ({
  useSample: () => ({ focusedId: SAMPLE_ID })
}))

vi.mock('@/stores/data/modules/peakAssignment/run', () => ({
  usePeakAssignmentRun: () => ({
    focused: {
      peak_assignment_run_id: 'run-1',
      sample_item_id: 'si-1',
      status: 'completed'
    }
  })
}))

vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: {}, onLogin: vi.fn() }) }))

let SAMPLE_ID = 'si-1'

// An M0 and its isotopologue, as the engine writes them. The isotopologue carries the
// M0's formula verbatim; only the peak differs.
const M0 = {
  peak_assignment_id: 'pa-m0',
  sample_peak_id: 'p1',
  sample_peak_mz: 181.07,
  assigned_formula: 'C6H12O6',
  ionization_mechanism_id: 'm1',
  role: 'M0',
  tier: 'assigned',
  source: 'database'
}
const CHILD = {
  peak_assignment_id: 'pa-c1',
  sample_peak_id: 'p2',
  sample_peak_mz: 182.07,
  assigned_formula: 'C6H12O6',
  ionization_mechanism_id: 'm1',
  role: 'iso_child',
  tier: 'assigned',
  source: 'database',
  owner_peak_assignment_id: 'pa-m0'
}

// What the run looks like after the override landed: the M0 carries the
// promoted formula and is marked manual, and its isotopologue has been demoted.
const CURATED = {
  ...M0,
  assigned_formula: 'C7H16O5',
  source: 'manual',
  tier: 'candidate'
}
const DEMOTED = {
  ...CHILD,
  assigned_formula: null,
  role: 'unassigned',
  tier: 'unassigned',
  source: 'manual',
  owner_peak_assignment_id: null
}

const PROMOTE = {
  action: 'promote_alternative',
  alternative_index: 0,
  expected_formula: 'C7H16O5'
}

let usePeakAssignment

/** The ledger the paged loader will hand back on the next reload. */
const servePage = (rows) => get.mockResolvedValue({ data: { data: rows, total: rows.length } })

beforeEach(async () => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  SAMPLE_ID = 'si-1'
  servePage([M0, CHILD])
  patch.mockResolvedValue({})
  ;({ usePeakAssignment } = await import('@/stores/data/modules/peakAssignment/assignment'))
})

describe('peakAssignment curate()', () => {
  const patched = () => patch.mock.calls[0]

  it('patches the named assignment with the action verbatim', async () => {
    const store = usePeakAssignment()
    servePage([CURATED, DEMOTED])

    await store.curate('pa-m0', PROMOTE)

    expect(patch).toHaveBeenCalledTimes(1)
    const [url, body] = patched()
    expect(url).toBe('/peak-assignments/sample/si-1/assignment/pa-m0')
    expect(body).toEqual(PROMOTE)
  })

  // The one rule that differs from a verdict's. `verify()` rewrites the target
  // to the family M0 on the caller's behalf; an override must not, or a "use
  // this" on an isotopologue's third alternative would commit the M0's third.
  it('writes against the row it was given, not the family M0', async () => {
    const store = usePeakAssignment()
    servePage([CURATED, DEMOTED])

    await store.curate('pa-c1', { action: 'promote_alternative', alternative_index: 2 })

    expect(patched()[0]).toBe('/peak-assignments/sample/si-1/assignment/pa-c1')
  })

  it('reloads the run and answers with the curated row', async () => {
    const store = usePeakAssignment()
    await store.load('initial')
    expect(store.forPeak('p1').assigned_formula).toBe('C6H12O6')

    servePage([CURATED, DEMOTED])
    const row = await store.curate('pa-m0', PROMOTE)

    expect(row.assigned_formula).toBe('C7H16O5')
    expect(row.source).toBe('manual')
    // The isotopologue the override displaced comes back demoted, which is why the
    // action reloads instead of patching the one row it named.
    expect(store.forPeak('p2').tier).toBe('unassigned')
  })

  // An undo answers through the same call: the list holds the run's rows
  // again, and their cached details, with the note of the change, are dropped.
  it('shows the restored rows after an undo, with no page reload', async () => {
    const store = usePeakAssignment()
    await store.load('initial')
    servePage([CURATED, DEMOTED])
    await store.curate('pa-m0', PROMOTE)
    get.mockResolvedValueOnce({
      data: { data: [{ ...CURATED, provenance: { manual: { action: 'promote_alternative' } } }] }
    })
    await store.loadDetail(store.forPeak('p1'))
    expect(store.detailOf('pa-m0').provenance.manual).toBeTruthy()

    servePage([{ ...M0 }, { ...CHILD }])
    const row = await store.curate('pa-m0', { ...PROMOTE, expected_formula: 'C6H12O6' })

    expect(row.assigned_formula).toBe('C6H12O6')
    expect(store.forPeak('p1').source).toBe('database')
    expect(store.childrenOf('pa-m0').map((line) => line.sample_peak_id)).toEqual(['p2'])
    expect(store.written.row.source).toBe('database')
    await nextTick()
    expect(store.detailOf('pa-m0')).toBeNull()
  })

  // Same reasoning as verify(): the caller treats a resolved curate() as "saved
  // and visible" and stops showing a spinner on the strength of it, so a refetch
  // that failed has to reach it - sync() records failures rather than rejecting.
  it('re-raises a refetch that failed', async () => {
    const store = usePeakAssignment()
    const refusal = new Error('503 Service Unavailable')
    get.mockRejectedValue(refusal)

    await expect(store.curate('pa-m0', PROMOTE)).rejects.toBe(refusal)
  })

  it('lets the write itself reject, so a refused override is not reported as saved', async () => {
    const store = usePeakAssignment()
    const forbidden = Object.assign(new Error('Forbidden'), { response: { status: 403 } })
    patch.mockRejectedValue(forbidden)

    await expect(store.curate('pa-m0', PROMOTE)).rejects.toBe(forbidden)
    expect(get).not.toHaveBeenCalled()
  })

  // The ledger shows the row a click wrote (PaneBrowserAssignment.vue): it
  // hears of it here, once the reload is in, so the row it reads is the one
  // the server wrote and not the one the click was made on.
  it('announces the written row once the reload is in', async () => {
    const store = usePeakAssignment()
    expect(store.written).toBeNull()
    servePage([CURATED, DEMOTED])

    await store.curate('pa-m0', PROMOTE)

    expect(store.written.sampleItemId).toBe('si-1')
    expect(store.written.row.assigned_formula).toBe('C7H16O5')
    const first = store.written

    await store.curate('pa-m0', PROMOTE)
    // The same row written again is announced again.
    expect(store.written).not.toBe(first)
    expect(store.written.seq).toBeGreaterThan(first.seq)
  })

  it('announces nothing when the write or the reload fails', async () => {
    const store = usePeakAssignment()
    get.mockRejectedValue(new Error('503 Service Unavailable'))
    await expect(store.curate('pa-m0', PROMOTE)).rejects.toThrow()
    expect(store.written).toBeNull()
  })

  it('does nothing without a focused sample or an assignment to curate', async () => {
    const store = usePeakAssignment()

    expect(await store.curate(null, PROMOTE)).toBeNull()
    SAMPLE_ID = null
    expect(await store.curate('pa-m0', PROMOTE)).toBeNull()
    expect(patch).not.toHaveBeenCalled()
  })
})

// What the ledger's tier chips count while its Targets chip is on (MAS-713):
// the store's histogram of the rows a target compound names, beside the run's.
describe('peakAssignment targetTierCounts', () => {
  it('counts the tiers of the rows a target compound names, beside every row', async () => {
    const OTHER = { ...M0, peak_assignment_id: 'pa-x', sample_peak_id: 'p9', tier: 'candidate' }
    servePage([
      { ...M0, target_compound_id: 'tc-1' },
      { ...CHILD, target_compound_id: 'tc-1' },
      OTHER
    ])
    const store = usePeakAssignment()
    await store.load()

    expect(store.targetTierCounts).toMatchObject({ assigned: 1, candidate: 0 })
    expect(store.tierCounts).toMatchObject({ assigned: 1, candidate: 1 })
  })
})
