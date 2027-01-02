import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

// Edit sample is not offered on an ingested sample: the server refuses an
// update that carries its type, whoever sends it.

const app = reactive({
  auth: { user: null },
  data: {
    workspace: { list: [] },
    batch: { focusedId: 'b-1', focused: null },
    sample: { focused: null, selected: [] }
  },
  ui: { notification: { push: vi.fn() } }
})
const copyText = vi.hoisted(() => vi.fn())

vi.mock('@/stores', () => ({ useApp: () => app }))
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/lib/clipboard', () => ({ copyText }))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: vi.fn() }) }))
vi.mock('@/lib/panes/PaneBrowserSample/stores/batchContextMenu.js', () => ({
  useBatchContextMenu: () => ({ hide: vi.fn() })
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores/customizerPopover.js', () => ({
  useCustomizerPopover: () => ({ hide: vi.fn() })
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores/clipboard.js', () => ({
  useClipboard: () => ({ samples: null, op: null })
}))

import { PROCESS_ACTIONS } from '@/lib/processActions'
import { useSampleContextMenu } from '@/lib/panes/PaneBrowserSample/stores/sampleContextMenu.js'

const REASON =
  "An acquisition sample is Mascope's record of its file and cannot be edited. Copy it into a batch of your own and edit the copy."
const USERS = {
  editor: { role_id: 200, is_superuser: false },
  owner: { role_id: 400, is_superuser: false },
  superuser: { role_id: 400, is_superuser: true }
}

let menu
const edit = () => menu.entries.find((entry) => entry.label === 'Edit sample')

function open(sample) {
  app.data.sample.focused = sample
  app.data.sample.selected = [sample]
  menu.row = sample
}

beforeEach(() => {
  setActivePinia(createPinia())
  menu = useSampleContextMenu()
})

describe('Process', () => {
  it('reads its names and descriptions off the one table', () => {
    open({ sample_item_id: 's-1' })
    const { recalibrate, refresh, rematch, detectPeaks } = PROCESS_ACTIONS
    expect(menu.entries.find(({ label }) => label === 'Process').items).toEqual(
      [recalibrate, refresh, rematch, detectPeaks].map((action) => expect.objectContaining(action))
    )
  })
})

describe('Copy name', () => {
  const copyName = () => menu.entries.find(({ label }) => /^Copy names?$/.test(label))
  const sample = (id) => ({ sample_item_id: id, sample_item_name: `Sample ${id}` })

  beforeEach(() => {
    copyText.mockReset().mockResolvedValue(true)
    app.ui.notification.push.mockReset()
  })

  it("puts the sample's name on the clipboard", async () => {
    open(sample('s-1'))
    expect(copyName().label).toBe('Copy name')
    expect(copyName().visible).toBeTruthy()
    await copyName().command()
    expect(copyText).toHaveBeenCalledExactlyOnceWith('Sample s-1')
    expect(app.ui.notification.push).not.toHaveBeenCalled()
  })

  it('copies the names of several selected samples, one per line', async () => {
    open(sample('s-1'))
    app.data.sample.selected = [sample('s-1'), sample('s-2')]
    expect(copyName().label).toBe('Copy names')
    await copyName().command()
    expect(copyText).toHaveBeenCalledExactlyOnceWith('Sample s-1\nSample s-2')
  })

  it('says so when the browser refuses', async () => {
    copyText.mockResolvedValue(false)
    open(sample('s-1'))
    await copyName().command()
    expect(app.ui.notification.push).toHaveBeenCalledWith(
      expect.objectContaining({ type: 'copy_to_clipboard', status: 'warning' })
    )
  })

  it('is not offered with no sample at hand', () => {
    app.data.sample.selected = []
    menu.row = null
    expect(copyName().visible).toBeFalsy()
  })
})

describe('Edit sample', () => {
  it.each(Object.keys(USERS))('is disabled with its reason on an ingested sample: %s', (user) => {
    app.auth.user = USERS[user]
    // Unlocked: the type decides, also for a sample a person gave that type.
    open({ sample_item_id: 's-1', sample_item_type: 'ACQUISITION', locked: 0 })

    expect(edit().visible).toBe(true)
    expect(edit().disabled).toBe(true)
    expect(edit().disabledReason).toBe(REASON)
  })

  it('does not open the dialog on an ingested sample even when run', () => {
    open({ sample_item_id: 's-1', sample_item_type: 'ACQUISITION', locked: 1 })

    edit().command()

    expect(menu.dialog.op).toBe(null)
  })

  it.each([0, 1])('edits a sample of a user type as before (locked: %i)', (locked) => {
    app.auth.user = USERS.editor
    open({ sample_item_id: 's-2', sample_item_type: 'SAMPLE', locked })

    expect(edit().visible).toBe(true)
    expect(edit().disabled).toBe(false)
    expect(edit().disabledReason).toBe(null)

    edit().command()
    expect(menu.dialog.op).toBe('update')
  })
})
