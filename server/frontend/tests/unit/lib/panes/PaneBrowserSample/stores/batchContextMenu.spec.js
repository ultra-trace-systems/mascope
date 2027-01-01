import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

import { PROCESS_ACTIONS } from '@/lib/processActions'

// Cut batch and Paste batch move a batch into another dataset. The menu offers
// the cut only where the move route would take it - not an ACQUISITION batch,
// not without the editor role, a locked batch or dataset only for a global
// admin - and the paste only into another dataset the user may edit, never a
// locked or ACQUISITION one. A pasted cut is dropped from the clipboard; a
// refused one stays, so it can be pasted elsewhere.

const app = reactive({
  auth: { user: null },
  data: {
    workspace: { focusedId: 'ws-1', focused: null, list: [] },
    dataset: { focusedId: 'ds-1', focused: null, list: [] },
    batch: { copy: vi.fn(), move: vi.fn(), focused: null },
    sample: { list: [], copy: vi.fn(), move: vi.fn() }
  }
})

const post = vi.fn()

vi.mock('@/stores', () => ({ useApp: () => app }))
vi.mock('@/api', () => ({ api: { http: { post: (...args) => post(...args) } } }))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: vi.fn() }) }))
vi.mock('@/lib/dialogs', () => ({ useBatchDeleteDialog: () => vi.fn() }))
vi.mock('@/lib/panes/PaneBrowserSample/stores/sampleContextMenu.js', () => ({
  useSampleContextMenu: () => ({ hide: vi.fn() })
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores/customizerPopover.js', () => ({
  useCustomizerPopover: () => ({ hide: vi.fn() })
}))

const BATCH = {
  sample_batch_id: 'b-1',
  sample_batch_name: 'Morning QC',
  sample_batch_description: '',
  sample_batch_type: 'MEASUREMENT',
  dataset_id: 'ds-1',
  locked: 0
}
const EDITOR = { role_id: 200, is_superuser: false }
const ADMIN = { role_id: 300, is_superuser: false }

let menu
let clipboard
const originalExecCommand = document.execCommand

const entry = (label) => menu.entries.find((e) => e.label === label)

beforeEach(async () => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  vi.resetModules()
  vi.stubGlobal('navigator', {})
  document.execCommand = vi.fn(() => true)
  app.auth.user = EDITOR
  app.data.workspace.focused = { workspace_id: 'ws-1', is_system: false, my_role: 'editor' }
  app.data.dataset.focusedId = 'ds-1'
  app.data.dataset.focused = { dataset_id: 'ds-1', dataset_type: 'STANDARD', locked: 0 }
  app.data.dataset.list = [
    app.data.dataset.focused,
    { dataset_id: 'ds-2', dataset_type: 'STANDARD', locked: 0 }
  ]
  const { useBatchContextMenu } =
    await import('@/lib/panes/PaneBrowserSample/stores/batchContextMenu.js')
  const { useClipboard } = await import('@/lib/panes/PaneBrowserSample/stores/clipboard.js')
  menu = useBatchContextMenu()
  clipboard = useClipboard()
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.execCommand = originalExecCommand
})

// Cut the batch on its row, then open the other dataset's empty space.
async function cutAndOpen(target = { dataset_id: 'ds-2', dataset_type: 'STANDARD', locked: 0 }) {
  await menu.onClick({ data: BATCH })
  entry('Cut batch').command()
  await vi.waitFor(() => expect(clipboard.op).toBe('cut'))
  app.data.dataset.focusedId = target.dataset_id
  app.data.dataset.focused = target
  await menu.onClick({ data: null })
}

describe('batch context menu: cut batch', () => {
  it('is offered on an editable batch', async () => {
    await menu.onClick({ data: BATCH })
    expect(entry('Cut batch').visible).toBe(true)
  })

  it('is not offered on an acquisition batch', async () => {
    await menu.onClick({ data: { ...BATCH, sample_batch_type: 'ACQUISITION' } })
    expect(entry('Cut batch').visible).toBe(false)
  })

  it('is not offered to a guest of the workspace', async () => {
    app.data.workspace.focused.my_role = 'guest'
    await menu.onClick({ data: BATCH })
    expect(entry('Cut batch').visible).toBe(false)
  })

  it('is offered on a locked batch or dataset only to a global admin', async () => {
    await menu.onClick({ data: { ...BATCH, locked: 1 } })
    expect(entry('Cut batch').visible).toBe(false)

    await menu.onClick({ data: BATCH })
    app.data.dataset.focused.locked = 1
    expect(entry('Cut batch').visible).toBe(false)

    app.auth.user = ADMIN
    expect(entry('Cut batch').visible).toBe(true)
    await menu.onClick({ data: { ...BATCH, locked: 1 } })
    expect(entry('Cut batch').visible).toBe(true)
  })

  // The sidebar's outline lists the batches of a dataset that is not focused
  // as well: the lock that counts is the one of the batch's own dataset.
  it("reads the lock of the batch's own dataset, focused or not", async () => {
    const OTHER = { ...BATCH, sample_batch_id: 'b-2', dataset_id: 'ds-2' }
    app.data.dataset.list[1].locked = 1

    await menu.onClick({ data: OTHER })
    expect(entry('Cut batch').visible).toBe(false)

    app.data.dataset.list[1].locked = 0
    app.data.dataset.focused.locked = 1
    await menu.onClick({ data: OTHER })
    expect(entry('Cut batch').visible).toBe(true)
  })
})

describe('batch context menu: paste a cut batch', () => {
  it('moves the batch into the focused dataset and drops the cut', async () => {
    await cutAndOpen()
    expect(entry('Paste batch').visible).toBe(true)

    await entry('Paste batch').command()

    expect(app.data.batch.move).toHaveBeenCalledWith({ sample_batch_id: 'b-1', dataset_id: 'ds-2' })
    expect(app.data.batch.copy).not.toHaveBeenCalled()
    expect(clipboard.batch).toBeNull()
  })

  it('keeps the cut when the move is refused', async () => {
    // The request layer shows the route's refusal as a toast and rethrows.
    app.data.batch.move.mockRejectedValueOnce(new Error('403'))
    await cutAndOpen()

    await expect(entry('Paste batch').command()).rejects.toThrow('403')
    expect(clipboard.batch?.sample_batch_id).toBe('b-1')
  })

  it('is not offered back into the dataset it came from', async () => {
    const show = vi.fn()
    menu.ref = { show, hide: vi.fn() }
    await cutAndOpen({ dataset_id: 'ds-1', dataset_type: 'STANDARD', locked: 0 })
    expect(entry('Paste batch').visible).toBe(false)
    // nothing to offer on the empty space, so no empty menu opens
    expect(show).toHaveBeenCalledTimes(1)
  })

  it('is not offered on a batch row', async () => {
    await cutAndOpen()
    await menu.onClick({ data: { ...BATCH, sample_batch_id: 'b-2', dataset_id: 'ds-2' } })
    expect(entry('Paste batch').visible).toBe(false)
  })

  it('is not offered into a locked or acquisition dataset', async () => {
    await cutAndOpen({ dataset_id: 'ds-2', dataset_type: 'STANDARD', locked: 1 })
    expect(entry('Paste batch').visible).toBe(false)

    app.data.dataset.focused = { dataset_id: 'ds-2', dataset_type: 'ACQUISITION', locked: 0 }
    expect(entry('Paste batch').visible).toBe(false)
  })

  it('is not offered into a dataset of a workspace the user only reads', async () => {
    await cutAndOpen()
    app.data.workspace.focused = { workspace_id: 'ws-2', is_system: false, my_role: 'guest' }
    expect(entry('Paste batch').visible).toBe(false)
  })

  it('is not offered into a system workspace', async () => {
    await cutAndOpen()
    app.data.workspace.focused = { workspace_id: 'ws-sys', is_system: true, my_role: 'owner' }
    expect(entry('Paste batch').visible).toBe(false)
  })
})

// The sidebar's outline opens the batch level's empty space from a dataset's
// "+" while a batch is open (MAS-712): `data: null` says so, where the
// breadcrumb's bare event is the open batch's.
describe('batch context menu: whose menu it is', () => {
  afterEach(() => {
    app.data.batch.focused = null
  })

  it('is the empty space for an event whose row is null, with a batch open', async () => {
    await menu.onClick({ data: BATCH })
    entry('Copy batch').command()
    await vi.waitFor(() => expect(clipboard.op).toBe('copy'))
    app.data.batch.focused = { ...BATCH, sample_batch_id: 'b-open' }

    await menu.onClick({ data: null, originalEvent: new MouseEvent('contextmenu') })

    expect(menu.row).toBeNull()
    expect(entry('Paste batch').visible).toBe(true)
  })

  it("is the open batch's for an event that names no row", async () => {
    app.data.batch.focused = { ...BATCH, sample_batch_id: 'b-open' }

    await menu.onClick(new MouseEvent('contextmenu'))

    expect(menu.row.sample_batch_id).toBe('b-open')
  })
})

describe('batch context menu: paste a copied batch', () => {
  it('still copies, wherever it is pasted', async () => {
    await menu.onClick({ data: BATCH })
    entry('Copy batch').command()
    await vi.waitFor(() => expect(clipboard.op).toBe('copy'))
    await menu.onClick({ data: null })

    expect(entry('Paste batch').visible).toBe(true)
    await entry('Paste batch').command()
    expect(app.data.batch.copy).toHaveBeenCalled()
    expect(app.data.batch.move).not.toHaveBeenCalled()
  })
})

describe('batch context menu: download raw files', () => {
  const rawFiles = () => entry('Download').items.find((item) => item.label === 'Raw files')

  it('asks the server for the whole batch, not the samples in view', async () => {
    await menu.onClick({ data: BATCH })
    expect(entry('Download').visible).toBe(true)

    rawFiles().command()

    expect(post).toHaveBeenCalledWith(
      '/file/download/batch',
      { sample_batch_id: 'b-1' },
      { use: 'process', type: 'download_sample_files' }
    )
  })

  it('is offered to a guest of the workspace', async () => {
    app.data.workspace.focused.my_role = 'guest'
    await menu.onClick({ data: BATCH })
    expect(entry('Download').visible).toBe(true)
    expect(rawFiles()).toBeDefined()
  })
})

// The sample table's "..." offers the same downloads, for the open batch.
describe('batch context menu: the downloads of a batch', () => {
  it('are those of the batch they are asked for', () => {
    const entries = menu.downloadEntries({ ...BATCH, sample_batch_id: 'b-9' })
    expect(entries.map(({ label }) => label)).toEqual(['Batch data', 'Raw files', 'Peak data'])
    entries[1].command()
    expect(post.mock.calls[0][1]).toEqual({ sample_batch_id: 'b-9' })
  })
})

describe('batch context menu: process', () => {
  it('reads its names and descriptions off the one table', async () => {
    await menu.onClick({ data: BATCH })
    const { recalibrate, refresh, rematch } = PROCESS_ACTIONS
    expect(entry('Process').items).toEqual(
      [recalibrate, refresh, rematch].map((action) => expect.objectContaining(action))
    )
  })
})

// A batch made from a sample filter keeps it, and the menu is where it takes
// in what the filter finds since (docs/dev/sample_filters_and_metadata.md,
// section 4.3). The route refuses a locked batch from everyone.
describe('batch context menu: refresh from the filter', () => {
  const RECIPE = { ...BATCH, source_filter: { filter: { v: 1 } } }
  const refresh = () => entry('Refresh from its filter')

  it('is offered on a batch that has one, and opens the preview', async () => {
    await menu.onClick({ data: RECIPE })
    expect(refresh().visible).toBe(true)
    expect(refresh().disabled).toBe(false)

    expect(menu.dialog.refresh).toBe(false)
    refresh().command()
    expect(menu.dialog.refresh).toBe(true)
  })

  it('is not offered on a batch without one, or beside the batches', async () => {
    await menu.onClick({ data: { ...BATCH, source_filter: null } })
    expect(refresh().visible).toBe(false)
    await menu.onClick({ data: null })
    expect(refresh().visible).toBe(false)
  })

  it('is off for a guest of the workspace', async () => {
    app.data.workspace.focused.my_role = 'guest'
    await menu.onClick({ data: RECIPE })
    expect(refresh().disabled).toBe(true)
  })

  it('is off on a locked batch, for an admin too', async () => {
    app.auth.user = ADMIN
    await menu.onClick({ data: { ...RECIPE, locked: 1 } })
    expect(refresh().disabled).toBe(true)
  })
})
