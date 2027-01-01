import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

// From a raw file to the samples made from it (docs/dev/raw_file_sample_links.md):
// the decisions as pure functions, and the action that follows a row's count.

const mocks = vi.hoisted(() => ({ app: null, open: null, get: null }))

vi.mock('@/api', () => ({ api: { http: { get: (...args) => mocks.get(...args) } } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/location', () => ({ useLocation: () => ({ open: mocks.open }) }))

import {
  emptyReason,
  groupByBatch,
  locationFor,
  timeWindowLabel,
  useSampleLinks
} from '@/lib/sampleLinks'

// One row of `GET /sample/files/{id}/items`.
const item = (id, batch, overrides = {}) => ({
  sample_file_id: 'f1',
  sample_item_id: id,
  sample_item_name: `sample ${id}`,
  sample_item_type: 'ONLINE',
  polarity: '-',
  t0: 0,
  t1: 1800,
  sample_batch_id: batch,
  sample_batch_name: `batch ${batch}`,
  sample_batch_type: 'ANALYSIS',
  dataset_id: `d-${batch}`,
  dataset_name: `dataset ${batch}`,
  workspace_id: `w-${batch}`,
  workspace_name: `workspace ${batch}`,
  workspace_is_system: false,
  workspace_status: 'active',
  ...overrides
})

describe('groupByBatch', () => {
  it("groups the items by batch, each group with its chain and in the answer's order", () => {
    const rows = [item('i1', 'b1'), item('i2', 'b2'), item('i3', 'b1')]

    const groups = groupByBatch(rows)

    expect(groups.map((g) => g.sample_batch_id)).toEqual(['b1', 'b2'])
    expect(groups[0]).toMatchObject({
      sample_batch_name: 'batch b1',
      sample_batch_type: 'ANALYSIS',
      dataset_id: 'd-b1',
      dataset_name: 'dataset b1',
      workspace_id: 'w-b1',
      workspace_name: 'workspace b1',
      workspace_is_system: false,
      workspace_status: 'active'
    })
    expect(groups[0].items.map((i) => i.sample_item_id)).toEqual(['i1', 'i3'])
    expect(groups[1].items.map((i) => i.sample_item_id)).toEqual(['i2'])
  })

  // The server puts them first already; the picker does not rest on it.
  it("puts the person's own workspaces before the instruments'", () => {
    const rows = [
      item('i1', 'acq', { workspace_is_system: true, sample_batch_type: 'ACQUISITION' }),
      item('i2', 'b2'),
      item('i3', 'b3')
    ]

    expect(groupByBatch(rows).map((g) => g.sample_batch_id)).toEqual(['b2', 'b3', 'acq'])
  })

  // A row that does not say leaves the group in place: the sort would read
  // an undefined as NaN and leave the order to chance.
  it('reads a row that does not say whether its workspace is a system one as not', () => {
    const rows = [item('i1', 'b1', { workspace_is_system: undefined })]

    expect(groupByBatch(rows)[0].workspace_is_system).toBe(false)
  })

  it('makes no group of no answer', () => {
    expect(groupByBatch([])).toEqual([])
    expect(groupByBatch(undefined)).toEqual([])
  })
})

describe('locationFor', () => {
  const [group] = groupByBatch([item('i1', 'b1'), item('i2', 'b1')])

  it('opens one item on the Sample tab', () => {
    expect(locationFor(group, [group.items[1]])).toEqual({
      workspace: 'w-b1',
      dataset: 'd-b1',
      batch: 'b1',
      samples: ['i2'],
      tab: 'sample',
      destination: null
    })
  })

  it("opens several on the Batch tab, the group's own by default", () => {
    expect(locationFor(group)).toEqual({
      workspace: 'w-b1',
      dataset: 'd-b1',
      batch: 'b1',
      samples: ['i1', 'i2'],
      tab: 'batch',
      destination: null
    })
  })

  it('opens a group of one item on the Sample tab', () => {
    const [single] = groupByBatch([item('i1', 'b1')])
    expect(locationFor(single).tab).toBe('sample')
  })
})

describe('emptyReason', () => {
  it.each([
    ['converted', 'Still being processed'],
    ['queued', 'Still being processed'],
    ['needs_chemistry', 'Choose its chemistry first'],
    ['done', 'No samples that you can open'],
    ['failed', 'No samples that you can open'],
    ['calibration_failed', 'No samples that you can open'],
    [null, 'No samples that you can open'],
    [undefined, 'No samples that you can open']
  ])('says why a %s file has nothing to open', (status, reason) => {
    expect(emptyReason({ processing_status: status })).toBe(reason)
  })
})

describe('timeWindowLabel', () => {
  it.each([
    [{ t0: 0, t1: 1800 }, '0-30 min'],
    [{ t0: 90, t1: 1234 }, '1.5-20.6 min'],
    [{ t0: 720, t1: null }, 'from 12 min'],
    [{ t0: null, t1: 300 }, 'to 5 min'],
    [{ t0: null, t1: null }, null],
    [{}, null]
  ])('reads %o as %s', (window, label) => {
    expect(timeWindowLabel(window)).toBe(label)
  })
})

describe('useSampleLinks.openSamples', () => {
  const FILE = {
    sample_file_id: 'f1',
    filename: 'Orbi_f1.raw',
    processing_status: 'done',
    sample_item_count: 2
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    mocks.open = vi.fn()
    mocks.get = vi.fn()
    mocks.app = reactive({
      data: {
        acquisition: { list: [{ ...FILE }] },
        finder: {
          list: [
            { ...FILE, sample_item_id: 'acq-1' },
            { ...FILE, sample_file_id: 'f2', sample_item_id: 'acq-2' }
          ]
        }
      },
      ui: { notification: { push: vi.fn() } }
    })
  })

  it("asks for the file's items", async () => {
    mocks.get.mockResolvedValue([item('i1', 'b1')])

    await useSampleLinks().openSamples(FILE)

    expect(mocks.get).toHaveBeenCalledWith(
      '/sample/files/f1/items',
      expect.objectContaining({ use: 'read' })
    )
  })

  it('opens the items of one batch at once', async () => {
    mocks.get.mockResolvedValue([item('i1', 'b1'), item('i2', 'b1')])
    const links = useSampleLinks()

    await links.openSamples(FILE)

    expect(mocks.open).toHaveBeenCalledWith(expect.objectContaining({ batch: 'b1', tab: 'batch' }))
    expect(links.picker).toBe(null)
  })

  it('opens a single item on the Sample tab', async () => {
    mocks.get.mockResolvedValue([item('i1', 'b1')])

    await useSampleLinks().openSamples(FILE)

    expect(mocks.open).toHaveBeenCalledWith(
      expect.objectContaining({ samples: ['i1'], tab: 'sample' })
    )
  })

  it('offers the picker for several batches, and goes nowhere yet', async () => {
    mocks.get.mockResolvedValue([item('i1', 'b1'), item('i2', 'b2')])
    const links = useSampleLinks()

    await links.openSamples(FILE)

    expect(mocks.open).not.toHaveBeenCalled()
    expect(links.picker.file).toEqual(FILE)
    expect(links.picker.groups.map((g) => g.sample_batch_id)).toEqual(['b1', 'b2'])
  })

  it('goes where the picker says, and shuts it', async () => {
    mocks.get.mockResolvedValue([item('i1', 'b1'), item('i2', 'b2')])
    const links = useSampleLinks()
    await links.openSamples(FILE)

    links.open({ batch: 'b2' })

    expect(mocks.open).toHaveBeenCalledWith({ batch: 'b2' })
    expect(links.picker).toBe(null)
  })

  it('shuts the picker when it is dismissed, going nowhere', async () => {
    mocks.get.mockResolvedValue([item('i1', 'b1'), item('i2', 'b2')])
    const links = useSampleLinks()
    await links.openSamples(FILE)

    links.closePicker()

    expect(links.picker).toBe(null)
    expect(mocks.open).not.toHaveBeenCalled()
  })

  // The count was stale: the file was re-processed, or its samples deleted,
  // since the list loaded.
  it('says why there is nothing to open, and sets the row to 0', async () => {
    mocks.get.mockResolvedValue([])
    const links = useSampleLinks()

    await links.openSamples({ ...FILE, processing_status: 'queued' })

    expect(mocks.open).not.toHaveBeenCalled()
    expect(links.picker).toBe(null)
    expect(mocks.app.ui.notification.push).toHaveBeenCalledWith({
      type: 'open_samples',
      status: 'info',
      message: 'Still being processed: Orbi_f1.raw'
    })
    expect(mocks.app.data.acquisition.list[0].sample_item_count).toBe(0)
    // The finder's row of the file carries the same count.
    expect(mocks.app.data.finder.list[0].sample_item_count).toBe(0)
    expect(mocks.app.data.finder.list[1].sample_item_count).toBe(2)
  })

  it('is busy while its request is out, and refuses a second click meanwhile', async () => {
    let answer
    mocks.get.mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    const links = useSampleLinks()

    const first = links.openSamples(FILE)
    expect(links.isBusy(FILE)).toBe(true)
    expect(links.isBusy({ sample_file_id: 'other' })).toBe(false)
    await links.openSamples(FILE)
    expect(mocks.get).toHaveBeenCalledTimes(1)

    answer([item('i1', 'b1')])
    await first
    expect(links.isBusy(FILE)).toBe(false)
    expect(mocks.open).toHaveBeenCalledTimes(1)
  })

  // The API layer has already put the failure on screen.
  it('goes nowhere and says nothing more when the request fails', async () => {
    mocks.get.mockRejectedValue(new Error('500'))
    const links = useSampleLinks()

    await links.openSamples(FILE)

    expect(links.isBusy(FILE)).toBe(false)
    expect(mocks.open).not.toHaveBeenCalled()
    expect(mocks.app.ui.notification.push).not.toHaveBeenCalled()
    expect(mocks.app.data.acquisition.list[0].sample_item_count).toBe(2)
  })

  // An answer the read handler could not read is not an empty one: it says
  // nothing about the file's samples.
  it('leaves the count alone on an answer it could not read', async () => {
    mocks.get.mockResolvedValue(undefined)

    await useSampleLinks().openSamples(FILE)

    expect(mocks.app.ui.notification.push).not.toHaveBeenCalled()
    expect(mocks.app.data.acquisition.list[0].sample_item_count).toBe(2)
  })
})
