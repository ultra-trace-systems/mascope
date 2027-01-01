import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick, reactive } from 'vue'
import { createPinia, getActivePinia, setActivePinia } from 'pinia'
import { flushPromises } from '@vue/test-utils'

// Which of the open batch's files the user may write the shared metadata of,
// asked of the server once per batch and set of files, and the writes.

vi.mock('@/api', () => ({ api: { http: { post: vi.fn(), patch: vi.fn() } } }))

const mockApp = reactive({
  data: {
    batch: { focusedId: 'b-1' },
    sample: {
      list: [
        { sample_item_id: 's-1', sample_batch_id: 'b-1', sample_file_id: 'f-1' },
        { sample_item_id: 's-2', sample_batch_id: 'b-1', sample_file_id: 'f-2' }
      ]
    }
  }
})
vi.mock('@/stores', () => ({ useApp: () => mockApp }))

import { api } from '@/api'
import { useAcquisitionMetadata } from '@/lib/panes/PaneBrowserSample/stores/acquisitionMetadata'

const records = (writable) =>
  ['f-1', 'f-2'].map((id) => ({ sample_file_id: id, writable: writable.includes(id) }))

// A store left from an earlier test would still watch the shared app.
afterEach(() => {
  getActivePinia()._s.forEach((store) => store.$dispose())
})

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  mockApp.data.batch.focusedId = 'b-1'
})

describe('what the user may write', () => {
  it("is asked of the server for the open batch's files", async () => {
    api.http.post.mockResolvedValue(records(['f-1']))
    const store = useAcquisitionMetadata()
    await flushPromises()
    expect(api.http.post).toHaveBeenCalledWith(
      '/metadata/acquisition/read',
      { sample_batch_id: 'b-1' },
      expect.objectContaining({ use: 'read' })
    )
    expect(store.canWrite({ sample_file_id: 'f-1' })).toBe(true)
    expect(store.canWrite({ sample_file_id: 'f-2' })).toBe(false)
  })

  it('is asked again for another batch, and a late answer for the old one is dropped', async () => {
    let answerOld
    api.http.post
      .mockImplementationOnce(() => new Promise((resolve) => (answerOld = resolve)))
      .mockResolvedValueOnce(records(['f-2']))
    const store = useAcquisitionMetadata()
    await nextTick()
    mockApp.data.batch.focusedId = 'b-2'
    mockApp.data.sample.list.push({
      sample_item_id: 's-3',
      sample_batch_id: 'b-2',
      sample_file_id: 'f-2'
    })
    await flushPromises()
    answerOld(records(['f-1', 'f-2']))
    await flushPromises()
    expect(api.http.post).toHaveBeenLastCalledWith(
      '/metadata/acquisition/read',
      { sample_batch_id: 'b-2' },
      expect.anything()
    )
    expect(store.canWrite({ sample_file_id: 'f-1' })).toBe(false)
    expect(store.canWrite({ sample_file_id: 'f-2' })).toBe(true)
    mockApp.data.sample.list.pop()
  })

  it('is asked again when a file is copied into the open batch', async () => {
    api.http.post.mockResolvedValueOnce(records([])).mockResolvedValueOnce(records(['f-1']))
    const store = useAcquisitionMetadata()
    await flushPromises()
    mockApp.data.sample.list.push({
      sample_item_id: 's-4',
      sample_batch_id: 'b-1',
      sample_file_id: 'f-9'
    })
    await flushPromises()
    expect(api.http.post).toHaveBeenCalledTimes(2)
    expect(store.canWrite({ sample_file_id: 'f-1' })).toBe(true)
    mockApp.data.sample.list.pop()
  })

  it('is nothing when the server refuses to say', async () => {
    api.http.post.mockRejectedValue(new Error('403'))
    const store = useAcquisitionMetadata()
    await flushPromises()
    expect(store.canWrite({ sample_file_id: 'f-1' })).toBe(false)
  })
})

describe('a write', () => {
  const site = { key: 'site', label: 'Site', type: 'text' }
  const depth = { key: 'depth', label: 'Depth', type: 'number' }

  it("sets the field on the sample's file", async () => {
    api.http.post.mockResolvedValue([])
    const store = useAcquisitionMetadata()
    expect(await store.write({ sample_file_id: 'f-1' }, site, 'Station 1')).toBeNull()
    expect(api.http.patch).toHaveBeenCalledWith(
      '/metadata/acquisition/f-1',
      { values: { site: 'Station 1' } },
      expect.objectContaining({ use: 'update' })
    )
  })

  it('unsets the field when the editor was emptied', async () => {
    api.http.post.mockResolvedValue([])
    const store = useAcquisitionMetadata()
    await store.write({ sample_file_id: 'f-2' }, site, '')
    expect(api.http.patch).toHaveBeenCalledWith(
      '/metadata/acquisition/f-2',
      { unset: ['site'] },
      expect.anything()
    )
  })

  it('sends nothing for an input that is no value, and says why', async () => {
    api.http.post.mockResolvedValue([])
    const store = useAcquisitionMetadata()
    expect(await store.write({ sample_file_id: 'f-1' }, depth, 'deep')).toBe(
      'Depth takes a number.'
    )
    expect(api.http.patch).not.toHaveBeenCalled()
  })
})
