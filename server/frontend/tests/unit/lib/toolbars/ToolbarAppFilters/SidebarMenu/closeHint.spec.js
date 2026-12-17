import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

// The Home menu's drawer cannot close while no workspace is focused. A close
// it refuses, from its X or from Esc, says why and turns to the Workspaces
// tab; picking a workspace takes the hint away and lets the drawer close.
// The real Drawer, Tabs and Message, on the real sidebar-menu store.

const mocks = vi.hoisted(() => ({ app: null }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: { user_id: 1 } }) }))
vi.mock('@/stores/data/modules/dataset', () => ({ useDataset: () => ({ focusedId: null }) }))
vi.mock('@/stores/data/modules/workspace', () => ({ workspaceIcon: () => '' }))
vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

vi.mock('@/lib/dialogs', () => ({ DialogWorkspaceOp: true, DialogWorkspaceMembership: true }))
vi.mock('@/lib/panes', async () => ({
  ...(await import('@/lib/panes/PaneBrowserSample/stores/batchTableConfig')),
  BatchContextMenu: true,
  DatasetContextMenu: true,
  DialogPasteIntoNew: true,
  useBatchContextMenu: () => ({}),
  useDatasetContextMenu: () => ({})
}))
const pane = vi.hoisted(() => ({ default: { template: '<div><slot /></div>' } }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/WorkspacePane.vue', () => pane)
// The Settings pane holds a real modal Dialog, as Change password does, opened
// by the test through `settingsDialog.open`.
const settingsDialog = vi.hoisted(() => ({ open: false }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/UserSettingsPane.vue', async () => {
  const { reactive } = await import('vue')
  const Dialog = (await import('primevue/dialog')).default
  const state = reactive(settingsDialog)
  return {
    default: {
      components: { Dialog },
      setup: () => ({ state }),
      template:
        '<div><Dialog :visible="state.open" modal appendTo="body" header="Change password" /></div>'
    }
  }
})
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationOverlay.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/AboutPane.vue', () => pane)

import SidebarMenu from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue'
import { useSidebarMenu } from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js'

const HINT = 'Select a workspace to close the menu'

let pinia
let wrapper
let menu

const mountMenu = async ({ workspace = null } = {}) => {
  mocks.app = reactive({
    data: {
      batch: { focused: null, focusedId: null, unfocus: vi.fn() },
      dataset: { focused: null, focusedId: null, unfocus: vi.fn() },
      sample: { unfocus: vi.fn() },
      workspace: { focused: workspace }
    },
    auth: { user: { username: 'user' }, logout: vi.fn() },
    ui: {
      split: { left: 30 },
      help: { set: vi.fn() },
      notification: { clearRecentBadge: vi.fn() }
    }
  })
  menu = useSidebarMenu()
  wrapper = mount(SidebarMenu, {
    attachTo: document.body,
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: {}, ripple: {}, focustrap: {} },
      stubs: { ContextMenu: true, transition: false }
    }
  })
  await flushPromises()
}

const drawer = () => document.body.querySelector('.sidebar-drawer')
const hint = () => document.body.querySelector('.close-refused')
const closeButton = () => drawer().querySelector('.p-drawer-close-button')
const pressEscape = async () => {
  document.dispatchEvent(new KeyboardEvent('keydown', { code: 'Escape', key: 'Escape' }))
  await flushPromises()
}

beforeEach(() => {
  reactive(settingsDialog).open = false
  localStorage.clear()
  pinia = createPinia()
  setActivePinia(pinia)
})

afterEach(() => {
  wrapper?.unmount()
  disposePinia(pinia)
  document.body.innerHTML = ''
})

// MAS-156: the drawer's footer names who is signed in and holds no button;
// logging out is in the Settings tab's Account section.
describe('the Home menu footer', () => {
  it('says who is signed in and offers no Logout under every tab', async () => {
    await mountMenu()
    const footer = drawer().querySelector('.p-drawer-footer')

    expect(footer.textContent).toContain('Logged in as user')
    expect(footer.querySelector('button')).toBeNull()
  })
})

describe('closing the Home menu with no workspace focused', () => {
  it('opens by itself and shows no hint before a close is tried', async () => {
    await mountMenu()

    expect(menu.open).toBe(true)
    expect(drawer()).not.toBeNull()
    expect(hint()).toBeNull()
  })

  it('stays open from its X, says why and turns to the Workspaces tab', async () => {
    await mountMenu()
    menu.tab = 'settings'
    await flushPromises()

    closeButton().click()
    await flushPromises()

    expect(menu.open).toBe(true)
    expect(drawer()).not.toBeNull()
    expect(hint()?.textContent).toContain(HINT)
    expect(hint().closest('[role="alert"]')).not.toBeNull()
    expect(menu.tab).toBe('workspaces')
  })

  it('says why on Esc as well', async () => {
    await mountMenu()

    await pressEscape()

    expect(menu.open).toBe(true)
    expect(hint()?.textContent).toContain(HINT)
  })

  // Esc that dismisses a dialog opened from the drawer reaches the drawer's
  // keydown listener too: that is not a close of the menu, so no hint.
  it('shows no hint on Esc that dismisses a dialog opened from a pane', async () => {
    await mountMenu()
    menu.tab = 'settings'
    await flushPromises()
    reactive(settingsDialog).open = true
    await flushPromises()
    expect(document.body.querySelector('.p-dialog-mask')).not.toBeNull()

    await pressEscape()

    expect(menu.open).toBe(true)
    expect(menu.tab).toBe('settings')
    expect(hint()).toBeNull()
  })

  it('drops the hint once a workspace is picked, and then closes', async () => {
    await mountMenu()
    closeButton().click()
    await flushPromises()
    expect(hint()).not.toBeNull()

    mocks.app.data.workspace.focused = { workspace_name: 'Workspace 1' }
    await flushPromises()
    expect(hint()).toBeNull()

    closeButton().click()
    await flushPromises()
    expect(menu.open).toBe(false)
  })

  // The hint answers a close the user tried: when the workspace goes away
  // again (deleted, or left), the drawer reopens without it.
  it('starts without the hint when the workspace goes away again', async () => {
    await mountMenu()
    closeButton().click()
    await flushPromises()

    mocks.app.data.workspace.focused = { workspace_name: 'Workspace 1' }
    await flushPromises()
    mocks.app.data.workspace.focused = null
    await flushPromises()

    expect(menu.open).toBe(true)
    expect(hint()).toBeNull()
  })

  it('shows no hint on a close with a workspace focused', async () => {
    await mountMenu({ workspace: { workspace_name: 'Workspace 1' } })
    menu.open = true
    await flushPromises()

    closeButton().click()
    await flushPromises()

    expect(menu.open).toBe(false)
    expect(hint()).toBeNull()
  })
})
