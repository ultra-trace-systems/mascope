import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

// Moving a batch answers in the one request, with the moved batch, so it goes
// through the update handler (a success toast) rather than the background
// process one, which would wait for a notification that never comes.

const post = vi.fn()
const get = vi.fn()
const patch = vi.fn()
const put = vi.fn()

vi.mock('@/api', () => ({
  api: {
    http: {
      post: (...args) => post(...args),
      get: (...args) => get(...args),
      patch: (...args) => patch(...args),
      put: (...args) => put(...args)
    },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

vi.mock('@/stores/data/modules/dataset', () => ({
  useDataset: () => ({ focusedId: 'ds-1' })
}))

let useBatch

beforeEach(async () => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  ;({ useBatch } = await import('@/stores/data/modules/batch'))
})

describe('batch store: move', () => {
  it('posts the target dataset to the batch move route', async () => {
    useBatch().move({ sample_batch_id: 'b-1', dataset_id: 'ds-2' })

    const [url, body, config] = post.mock.calls[0]
    expect(url).toBe('/sample/batches/b-1/move')
    expect(body).toEqual({ dataset_id: 'ds-2' })
    expect(config.use).toBe('update')
    expect(config.type).toBe('move_batch')
  })
})

describe('batch store: assignment settings', () => {
  it("PATCHes the batch's settings alone, and leaves a refusal to the dialog", async () => {
    useBatch().saveAssignmentSettings({
      sample_batch_id: 'b-1',
      assignment_settings: { max_alternatives: 2 }
    })

    const [url, body, config] = patch.mock.calls[0]
    expect(url).toBe('/sample/batches/b-1')
    expect(body).toEqual({ assignment_settings: { max_alternatives: 2 } })
    expect(config).toMatchObject({ use: 'update', errors: 'inline' })
  })
})

// A batch made from a sample filter keeps it as its recipe. A refusal of any
// of the calls is the dialog's to say (docs/dev/sample_filters_and_metadata.md,
// section 4.3).
describe('batch store: a batch from a filter', () => {
  const filter = { v: 1, polarity: ['+'] }

  it('creates one, and answers with the batch and the samples it will hold', async () => {
    const batch = { sample_batch_id: 'b-9', sample_batch_name: 'Night' }
    post.mockResolvedValue({ data: { data: batch, count: 80 } })
    const body = { filter, dataset_id: 'ds-1', sample_batch_name: 'Night' }

    expect(await useBatch().createFromFilter(body)).toEqual({ batch, count: 80 })

    const [url, sent, config] = post.mock.calls[0]
    expect(url).toBe('/sample/batches/from-filter')
    expect(sent).toEqual(body)
    expect(config).toMatchObject({ type: 'create_batch_from_filter', errors: 'inline' })
    // Given up on, it would make the batch all the same.
    expect(config.timeout).toBeGreaterThan(20_000)
  })

  it('reads one batch as the server has it now', () => {
    useBatch().readNow({ sample_batch_id: 'b-1' })

    const [url, config] = get.mock.calls.at(-1)
    expect(url).toBe('/sample/batches/b-1')
    expect(config).toMatchObject({ use: 'read', type: 'read_batch', errors: 'inline' })
  })

  it('PUTs the filter a batch is refreshed from', () => {
    useBatch().saveRecipe({ sample_batch_id: 'b-1', filter })

    const [url, body, config] = put.mock.calls[0]
    expect(url).toBe('/sample/batches/b-1/recipe')
    expect(body).toEqual({ filter })
    expect(config).toMatchObject({ type: 'update_batch_recipe', errors: 'inline' })
  })

  it('previews a refresh with a read, which adds nothing', () => {
    useBatch().previewRefresh({ sample_batch_id: 'b-1' })

    const [url, config] = get.mock.calls.at(-1)
    expect(url).toBe('/sample/batches/b-1/refresh')
    expect(config).toMatchObject({ use: 'read', type: 'preview_batch_refresh', errors: 'inline' })
  })

  it('refreshes as a background task, with the excluded samples to take back', () => {
    useBatch().refresh({ sample_batch_id: 'b-1', re_include: ['key-1'] })
    useBatch().refresh({ sample_batch_id: 'b-1' })

    const [url, body, config] = post.mock.calls[0]
    expect(url).toBe('/sample/batches/b-1/refresh')
    expect(body).toEqual({ re_include: ['key-1'] })
    expect(config).toMatchObject({ use: 'process', type: 'refresh_batch', errors: 'inline' })
    expect(post.mock.calls[1][1]).toEqual({ re_include: [] })
  })
})
