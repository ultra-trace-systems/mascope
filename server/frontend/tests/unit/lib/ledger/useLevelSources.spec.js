import { describe, it, expect, vi, beforeEach } from 'vitest'

const get = vi.fn()
vi.mock('@/api', () => ({ api: { http: { get: (...args) => get(...args) } } }))
let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { useLevelSources } = await import('@/lib/ledger/useLevelSources.js')

// The level-sources read, which the ledger's popover and the batch card share.
// Each read is landed by the test.
let landings
beforeEach(() => {
  landings = []
  get.mockReset()
  get.mockImplementation(() => new Promise((resolve, reject) => landings.push({ resolve, reject })))
  app = { data: { batch: { focusedId: 'b-1' }, batchPeakRun: { viewingId: null } } }
})
const A = { batch_peak_id: 'bp-a' }
const B = { batch_peak_id: 'bp-b' }
const body = (name) => ({ data: { name } })

describe('useLevelSources', () => {
  it('hands the answer to the row it was asked for alone', async () => {
    const sources = useLevelSources()
    const read = sources.load(A)
    expect(sources.propsFor(A)).toEqual({
      sources: null,
      loading: true,
      error: null,
      snapshot: false
    })
    landings[0].resolve(body('a'))
    await read
    expect(sources.propsFor(A)).toMatchObject({ sources: { name: 'a' }, loading: false })
    expect(sources.propsFor(B).sources).toBeNull()
    expect(sources.propsFor(null).sources).toBeNull()
  })

  it('drops an answer, and a failure, that a newer read has passed', async () => {
    const sources = useLevelSources()
    const reads = [sources.load(A), sources.load(A), sources.load(A)]
    landings[0].resolve(body('first'))
    landings[1].reject(new Error('second'))
    await Promise.all(reads.slice(0, 2))
    expect(sources.propsFor(A)).toMatchObject({ sources: null, error: null, loading: true })
    landings[2].resolve(body('third'))
    await reads[2]
    expect(sources.propsFor(A)).toMatchObject({ sources: { name: 'third' }, loading: false })
  })

  it('keeps an answer while it is read again only where asked, and for its own row', async () => {
    const sources = useLevelSources()
    const first = sources.load(A)
    landings[0].resolve(body('a'))
    await first

    sources.load(A, { keep: true })
    expect(sources.propsFor(A)).toMatchObject({ sources: { name: 'a' }, loading: true })
    sources.load(B, { keep: true })
    expect(sources.propsFor(B).sources).toBeNull()

    const again = sources.load(A)
    landings.at(-1).resolve(body('a'))
    await again
    sources.load(A)
    expect(sources.propsFor(A).sources).toBeNull()
  })

  it('asks nothing for no row, no batch, or an earlier run', async () => {
    const sources = useLevelSources()
    await sources.load(null)
    app.data.batch.focusedId = null
    await sources.load(A)
    app.data.batch.focusedId = 'b-1'
    app.data.batchPeakRun.viewingId = 'run-old'
    await sources.load(A)
    expect(get).not.toHaveBeenCalled()
    expect(sources.propsFor(A)).toMatchObject({ loading: false, snapshot: true })
  })
})
