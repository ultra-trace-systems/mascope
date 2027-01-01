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
    sample: { focused: null, selected: [] },
    peak: { computeAll: vi.fn() }
  }
})

vi.mock('@/stores', () => ({ useApp: () => app }))
vi.mock('@/api', () => ({ api: {} }))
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
  app.auth.user = null
  app.data.workspace.list = []
  app.data.peak.computeAll.mockClear()
  setActivePinia(createPinia())
  menu = useSampleContextMenu()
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

// Detecting peaks writes onto the raw file, which a role in a workspace that
// only holds a sample of it does not allow.
describe('Detect peaks', () => {
  const detect = () =>
    menu.entries
      .find((entry) => entry.label === 'Process')
      .items.find((entry) => entry.label === 'Detect peaks')
  const own = { workspace_name: 'Project', is_system: false, my_role: 'owner' }
  const acquisitions = (my_role) => ({
    workspace_name: 'Acquisitions orbion',
    instrument: 'orbion',
    is_system: true,
    my_role
  })
  const sample = { sample_item_id: 's-1', sample_item_type: 'SAMPLE', instrument: 'orbion' }

  it('is disabled for a file the user may only read, and says whose role is missing', async () => {
    app.auth.user = USERS.editor
    app.data.workspace.list = [own]
    open(sample)

    expect(detect().disabled).toBe(true)
    expect(detect().disabledReason).toContain('admin role in the workspace Acquisitions orbion')

    await detect().command()
    expect(app.data.peak.computeAll).not.toHaveBeenCalled()
  })

  it('runs for an admin of the instrument', async () => {
    app.auth.user = USERS.editor
    app.data.workspace.list = [own, acquisitions('admin')]
    open(sample)

    expect(detect().disabled).toBe(false)
    expect(detect().disabledReason).toBe(null)

    await detect().command()
    expect(app.data.peak.computeAll).toHaveBeenCalledWith(menu.row)
  })
})
