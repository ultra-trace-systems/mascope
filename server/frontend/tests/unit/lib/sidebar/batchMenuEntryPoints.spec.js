import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'

// A batch has one menu, however it is opened: a right-click on its node in the
// sidebar, the "..." at the end of its name, and the "..." beside the top bar's
// breadcrumb. On the real store and the real menu component, each opens the
// one menu on the one model.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: { user_id: 1 }, onLogin: vi.fn() }) }))
vi.mock('@/stores/data/modules/workspace', async (importOriginal) => ({
  ...(await importOriginal()),
  workspaceIcon: () => 'ph-flask'
}))
vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn().mockResolvedValue([]) },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({ require: vi.fn() }) }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))
vi.mock('@/lib/base', () => ({ BaseCountBadge: true, BaseStatusIcon: true }))
vi.mock('@/lib/dialogs', () => ({
  DialogBatchOp: true,
  DialogBatchRefresh: true,
  DialogCalibration: true,
  DialogWorkspaceOp: true,
  DialogWorkspaceMembership: true,
  useBatchDeleteDialog: () => vi.fn()
}))
vi.mock('@/lib/panes', async () => ({
  ...(await import('@/lib/panes/PaneBrowserSample/stores')),
  BatchContextMenu: (await import('@/lib/panes/PaneBrowserSample/BatchContextMenu.vue')).default,
  DatasetContextMenu: true,
  DialogPasteIntoNew: true
}))
const pane = vi.hoisted(() => ({ default: { template: '<div />' } }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/UserSettingsPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/AboutPane.vue', () => pane)

import SidebarOutline from '@/lib/sidebar/SidebarOutline.vue'
import SidebarMenu from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue'
import { useBatchContextMenu } from '@/lib/panes/PaneBrowserSample/stores'

const WORKSPACE = { workspace_id: 'w1', workspace_name: 'Lab', is_system: false }
const DATASET = { dataset_id: 'd1', dataset_name: 'Alpha' }
const BATCH = {
  sample_batch_id: 'b1',
  sample_batch_name: 'Run 1',
  dataset_id: 'd1',
  status: 'ready'
}

// Every menu that opened.
const opened = []
const MenuStub = {
  props: ['model'],
  methods: {
    show() {
      opened.push(this)
    },
    hide() {}
  },
  template: '<div />'
}

let pinia
let wrappers

beforeEach(async () => {
  pinia = createPinia()
  setActivePinia(pinia)
  opened.length = 0
  const level = (key, record) => ({
    list: [record],
    focused: record,
    focusedId: record[key],
    pending: false,
    focus: vi.fn(),
    unfocus: vi.fn()
  })
  mocks.app = reactive({
    auth: { user: { username: 'user', role_id: 400 } },
    data: {
      workspace: level('workspace_id', WORKSPACE),
      dataset: level('dataset_id', DATASET),
      batch: level('sample_batch_id', BATCH),
      sample: { list: [], selected: [] }
    },
    ui: {
      destination: { active: null, home: vi.fn() },
      sidebar: { closeFlyout: vi.fn() },
      split: { left: 30 },
      help: { set: vi.fn() },
      notification: { clearRecentBadge: vi.fn() }
    }
  })
  const global = {
    directives: { tooltip: {} },
    stubs: {
      Button: { template: '<button><slot /></button>' },
      BaseContextMenu: MenuStub,
      ContextMenu: true,
      Drawer: true,
      Tabs: true
    }
  }
  wrappers = {
    topBar: mount(SidebarMenu, { global }),
    outline: mount(SidebarOutline, { global })
  }
  await flushPromises()
})
afterEach(() => {
  for (const wrapper of Object.values(wrappers)) wrapper.unmount()
  disposePinia(pinia)
})

describe("the batch's menu", () => {
  it('is one menu on one model from a right-click, the tree and the top bar', async () => {
    const button = 'button[aria-label="Actions for batch Run 1"]'
    const name = wrappers.outline.findAll('.name').find((found) => found.text() === 'Run 1')

    await name.trigger('contextmenu')
    await flushPromises()
    await wrappers.outline.get(button).trigger('click')
    await flushPromises()
    await wrappers.topBar.get(button).trigger('click')
    await flushPromises()

    expect(opened).toHaveLength(3)
    const store = useBatchContextMenu()
    expect(store.row).toEqual(BATCH)
    for (const menu of opened) {
      expect(menu).toBe(opened[0])
      expect(menu.$props.model).toBe(store.entries)
    }
    expect(store.entries.some(({ label }) => label === 'Process')).toBe(true)
  })
})
