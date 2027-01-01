import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const post = vi.fn()
vi.mock('@/api', () => ({ api: { http: { post: (...args) => post(...args) } } }))

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const focusSamplePeak = vi.fn(() => Promise.resolve('peak'))
vi.mock('@/lib/panes/PaneBrowserSample/stores/focusSamplePeak.js', () => ({
  focusSamplePeak: (...args) => focusSamplePeak(...args)
}))

const { brightestMember, measuredMembers, useBatchPeakJump } =
  await import('@/lib/panes/PaneBrowserMatch/stores/batchPeakJump.js')

const SAMPLES = [
  { sample_item_id: 's-1', sample_item_name: 'S1' },
  { sample_item_id: 's-2', sample_item_name: 'S2' },
  { sample_item_id: 's-3', sample_item_name: 'S3' }
]

/** A series record as the route serves it: parallel arrays over the members. */
const series = (ids, intensities, peaks) => ({
  batch_peak_id: 'bp-1',
  peak_series: { sample_item_ids: ids, intensities, sample_peak_ids: peaks }
})

function makeApp({ viewingId = null } = {}) {
  return {
    data: {
      batch: { focusedId: 'b-1' },
      batchPeakRun: { viewingId },
      sample: { list: SAMPLES }
    },
    ui: { notification: { push: vi.fn() } }
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  app = makeApp()
})

// What `opened` carries of a ledger row that names no reading of its own.
const NO_READING = {
  consensus_formula: null,
  consensus_ion_formula: null,
  consensus_tier: null,
  consensus_role: null,
  support_fraction: null,
  n_present: null,
  n_assigned: null,
  n_winner: null,
  is_ambiguous: false,
  tier_reasons: null,
  member_engines: null
}

describe('brightestMember', () => {
  it('picks the member with the highest intensity, with its peak', () => {
    expect(
      brightestMember(series(['s-1', 's-2', 's-3'], [10, 300, 42], ['p1', 'p2', 'p3']))
    ).toEqual({ sample_item_id: 's-2', sample_peak_id: 'p2', intensity: 300 })
  })

  it('skips members without an intensity and keeps the first of equals', () => {
    expect(
      brightestMember(series(['s-1', 's-2', 's-3'], [null, 7, 7], ['p1', 'p2', 'p3']))
    ).toMatchObject({ sample_item_id: 's-2' })
  })

  it('answers nothing for an empty or absent series', () => {
    expect(brightestMember(null)).toBeNull()
    expect(brightestMember(series([], [], []))).toBeNull()
    expect(brightestMember(series(['s-1'], [null], ['p1']))).toBeNull()
  })

  it('tolerates a series without peak ids', () => {
    expect(
      brightestMember({ peak_series: { sample_item_ids: ['s-1'], intensities: [1] } })
    ).toEqual({ sample_item_id: 's-1', sample_peak_id: null, intensity: 1 })
  })
})

describe('measuredMembers', () => {
  it('lists the measured members brightest first, equals in series order', () => {
    expect(
      measuredMembers(series(['s-1', 's-2', 's-3', 's-4'], [7, null, 300, 7], ['a', 'b', 'c', 'd']))
    ).toEqual([
      { sample_item_id: 's-3', sample_peak_id: 'c', intensity: 300 },
      { sample_item_id: 's-1', sample_peak_id: 'a', intensity: 7 },
      { sample_item_id: 's-4', sample_peak_id: 'd', intensity: 7 }
    ])
  })

  it('answers no members for an absent series', () => {
    expect(measuredMembers(null)).toEqual([])
  })
})

describe('useBatchPeakJump', () => {
  it('reads the series of the one anchor and opens its brightest sample on that peak', async () => {
    post.mockResolvedValue([series(['s-1', 's-2'], [10, 300], ['p1', 'p2'])])
    const jump = useBatchPeakJump()

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1', n_present: 2 })

    expect(post).toHaveBeenCalledWith(
      '/batch-peaks/records/series',
      { sample_batch_id: 'b-1', batch_peak_ids: ['bp-1'] },
      expect.objectContaining({ use: 'read', errors: 'inline' })
    )
    expect(focusSamplePeak).toHaveBeenCalledWith(app, SAMPLES[1], 'p2')
    expect(app.ui.notification.push).not.toHaveBeenCalled()
    expect(jump.pendingId).toBeNull()
  })

  it('keeps the loaded members it opened, brightest first, for the card to step through', async () => {
    post.mockResolvedValue([
      series(['s-1', 's-9', 's-2', 's-3'], [10, 50, 300, null], ['p1', 'p9', 'p2', 'p3'])
    ])
    const jump = useBatchPeakJump()
    expect(jump.opened).toBeNull()

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })

    // s-9 is not among the loaded samples, and s-3 was not measured. A row
    // with no reading carries none.
    expect(jump.opened).toEqual({
      batch_peak_id: 'bp-1',
      sample_batch_id: 'b-1',
      ...NO_READING,
      members: [
        { sample_item_id: 's-2', sample_peak_id: 'p2', intensity: 300 },
        { sample_item_id: 's-1', sample_peak_id: 'p1', intensity: 10 }
      ],
      level: null
    })
  })

  it("keeps the batch row's reading beside the members, for the card to name", async () => {
    const HELD = [{ rule: 'persistence_only', detail: 'searched on persistence', caps: true }]
    post.mockResolvedValue([series(['s-1', 's-2'], [10, 300], ['p1', 'p2'])])
    const jump = useBatchPeakJump()
    const row = {
      batch_peak_id: 'bp-1',
      mz: 89.0244,
      consensus_formula: 'C3H6O3',
      consensus_ion_formula: 'C3H5O3-',
      consensus_tier: 'candidate',
      consensus_role: null,
      support_fraction: 0.6667,
      n_present: 3,
      n_assigned: 3,
      n_winner: 2,
      is_ambiguous: true,
      tier_reasons: HELD,
      member_engines: { mascope: 2, peaky: 1 }
    }

    await jump.jumpToBrightest(row)

    expect(jump.opened).toMatchObject({
      consensus_formula: 'C3H6O3',
      consensus_ion_formula: 'C3H5O3-',
      consensus_tier: 'candidate',
      consensus_role: null,
      support_fraction: 0.6667,
      n_present: 3,
      n_assigned: 3,
      n_winner: 2,
      is_ambiguous: true,
      tier_reasons: HELD,
      member_engines: { mascope: 2, peaky: 1 }
    })
    expect(jump.opened.mz).toBeUndefined()

    // The level popover's member carries the same row's reading.
    const member = { sample_item_id: 's-1', sample_peak_id: 'p1', intensity: 10 }
    await jump.openMember({ ...row, consensus_role: 'reagent' }, member, [member], '4a')
    expect(jump.opened).toMatchObject({ consensus_formula: 'C3H6O3', consensus_role: 'reagent' })
  })

  it("opens a level's member on its peak, the card stepping through that level's members", async () => {
    const jump = useBatchPeakJump()
    const at4a = [
      { sample_item_id: 's-3', sample_peak_id: 'p3', intensity: 90, level: '4a' },
      { sample_item_id: 's-9', sample_peak_id: 'p9', intensity: 50, level: '4a' },
      { sample_item_id: 's-1', sample_peak_id: 'p1', intensity: 10, level: '4a' }
    ]

    expect(await jump.openMember({ batch_peak_id: 'bp-1' }, at4a[2], at4a, '4a')).toBe('peak')

    // No series read: the members came with the level's read.
    expect(post).not.toHaveBeenCalled()
    expect(focusSamplePeak).toHaveBeenCalledWith(app, SAMPLES[0], 'p1')
    // s-9 is not among the loaded samples; the order stays brightest first.
    expect(jump.opened).toEqual({
      batch_peak_id: 'bp-1',
      sample_batch_id: 'b-1',
      ...NO_READING,
      members: [at4a[0], at4a[2]],
      level: '4a'
    })
  })

  it("marks the way back to the row before opening a level's member", async () => {
    const { useBatchLedgerReturn } =
      await import('@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js')
    const jump = useBatchPeakJump()
    const ledgerReturn = useBatchLedgerReturn()
    const leave = vi.spyOn(ledgerReturn, 'leaveFromRow')
    const member = { sample_item_id: 's-3', sample_peak_id: 'p3', intensity: 90, level: '4a' }
    focusSamplePeak.mockImplementationOnce(() => {
      expect(leave).toHaveBeenCalledWith('bp-1', 's-3')
      return Promise.resolve('peak')
    })

    await jump.openMember({ batch_peak_id: 'bp-1' }, member, [member], '4a')

    expect(focusSamplePeak).toHaveBeenCalled()
    ledgerReturn.$dispose()
  })

  it("says when a level's member is not among the loaded samples, and opens nothing", async () => {
    const jump = useBatchPeakJump()
    const member = { sample_item_id: 's-9', sample_peak_id: 'p9', intensity: 50, level: '5a' }

    expect(await jump.openMember({ batch_peak_id: 'bp-1' }, member, [member], '5a')).toBeNull()

    expect(focusSamplePeak).not.toHaveBeenCalled()
    expect(jump.opened).toBeNull()
    expect(app.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({ message: expect.stringContaining('not among the loaded samples') })
    )
  })

  it('opens another member of the batch peak it opened, on its peak', async () => {
    post.mockResolvedValue([series(['s-1', 's-2'], [10, 300], ['p1', 'p2'])])
    const jump = useBatchPeakJump()
    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })
    focusSamplePeak.mockClear()

    expect(await jump.stepTo(1)).toBe('peak')
    expect(focusSamplePeak).toHaveBeenCalledWith(app, SAMPLES[0], 'p1')

    focusSamplePeak.mockResolvedValueOnce('missing')
    await jump.stepTo(0)
    expect(app.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({ message: expect.stringContaining('only the sample') })
    )

    focusSamplePeak.mockClear()
    expect(await jump.stepTo(5)).toBeNull()
    expect(focusSamplePeak).not.toHaveBeenCalled()
  })

  // The way back (stores/batchLedgerReturn.js): the jump is a step of the
  // browser's history, written before the sample opens, and a step through
  // the members moves that step to the new sample.
  it("writes the jump as a history step back to its row, and moves it with a member's step", async () => {
    const { useBatchLedgerReturn } =
      await import('@/lib/panes/PaneBrowserMatch/stores/batchLedgerReturn.js')
    post.mockResolvedValue([series(['s-1', 's-2'], [10, 300], ['p1', 'p2'])])
    const jump = useBatchPeakJump()
    const ledgerReturn = useBatchLedgerReturn()
    const leave = vi.spyOn(ledgerReturn, 'leaveFromRow')
    const stepped = vi.spyOn(ledgerReturn, 'stepped')
    focusSamplePeak.mockImplementationOnce(() => {
      expect(leave).toHaveBeenCalledWith('bp-1', 's-2')
      return Promise.resolve('peak')
    })

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })
    expect(leave).toHaveBeenCalledTimes(1)
    expect(ledgerReturn.origin).toMatchObject({ batch_peak_id: 'bp-1', sample_item_id: 's-2' })

    await jump.stepTo(1)
    expect(stepped).toHaveBeenCalledWith('s-1')
    expect(ledgerReturn.origin).toMatchObject({ batch_peak_id: 'bp-1', sample_item_id: 's-1' })

    // No member, no step.
    stepped.mockClear()
    await jump.stepTo(5)
    expect(stepped).not.toHaveBeenCalled()
    ledgerReturn.$dispose()
  })

  it('reads the run on screen, so an earlier run opens where it was brightest then', async () => {
    app = makeApp({ viewingId: 'run-old' })
    post.mockResolvedValue([series(['s-1'], [10], ['p1'])])
    const jump = useBatchPeakJump()

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })

    expect(post.mock.calls[0][1]).toEqual({
      sample_batch_id: 'b-1',
      batch_peak_ids: ['bp-1'],
      batch_peak_run_id: 'run-old'
    })
  })

  it('marks the row while the jump is in flight and refuses a second one meanwhile', async () => {
    let release
    post.mockReturnValue(new Promise((resolve) => (release = resolve)))
    const jump = useBatchPeakJump()

    const first = jump.jumpToBrightest({ batch_peak_id: 'bp-1' })
    expect(jump.pendingId).toBe('bp-1')
    await jump.jumpToBrightest({ batch_peak_id: 'bp-2' })
    expect(post).toHaveBeenCalledTimes(1)

    release([series(['s-1'], [10], ['p1'])])
    await first
    expect(jump.pendingId).toBeNull()
  })

  it('says when no loaded sample holds the peak, and opens nothing', async () => {
    post.mockResolvedValue([series(['s-9'], [10], ['p9'])])
    const jump = useBatchPeakJump()

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })

    expect(focusSamplePeak).not.toHaveBeenCalled()
    expect(app.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({
        status: 'warning',
        message: expect.stringContaining('has a measured peak of this batch peak')
      })
    )
  })

  it('says when the sample opened but its peak list lacks the peak', async () => {
    post.mockResolvedValue([series(['s-1'], [10], ['p1'])])
    focusSamplePeak.mockResolvedValueOnce('missing')
    const jump = useBatchPeakJump()

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })

    expect(app.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({
        status: 'warning',
        message: expect.stringContaining('only the sample')
      })
    )
  })

  it('reports a failed read as an error and clears the in-flight mark', async () => {
    post.mockRejectedValue(new Error('boom'))
    const jump = useBatchPeakJump()

    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })

    expect(app.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({ status: 'error' })
    )
    expect(jump.pendingId).toBeNull()
  })

  it('does nothing without a focused batch or a batch peak', async () => {
    app = makeApp()
    app.data.batch.focusedId = null
    const jump = useBatchPeakJump()
    await jump.jumpToBrightest({ batch_peak_id: 'bp-1' })
    await jump.jumpToBrightest(null)
    expect(post).not.toHaveBeenCalled()
  })
})
