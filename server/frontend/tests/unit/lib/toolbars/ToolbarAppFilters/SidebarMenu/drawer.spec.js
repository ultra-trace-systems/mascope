import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

// The drawer the navigation sidebar's foot opens: Notifications, Settings
// and About. The workspaces moved to the sidebar's switcher (MAS-712), so the
// drawer neither opens by itself with no workspace nor refuses to close.
// The real Drawer and Tabs, on the real sidebar-menu store.

const mocks = vi.hoisted(() => ({ app: null }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: { user_id: 1 } }) }))
vi.mock('@/stores/data/modules/dataset', () => ({ useDataset: () => ({ focusedId: null }) }))
vi.mock('@/stores/data/modules/workspace', async (importOriginal) => ({
  ...(await importOriginal()),
  workspaceIcon: () => ''
}))
vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn() },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

vi.mock('@/lib/dialogs', () => ({ DialogWorkspaceOp: true, DialogWorkspaceMembership: true }))
vi.mock('@/lib/panes', async () => ({
  BatchContextMenu: true,
  DatasetContextMenu: true,
  DialogPasteIntoNew: true,
  useBatchContextMenu: () => ({}),
  useDatasetContextMenu: () => ({})
}))
const pane = vi.hoisted(() => ({ default: { template: '<div><slot /></div>' } }))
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
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/AboutPane.vue', () => pane)

import SidebarMenu from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue'
import { useSidebarMenu } from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js'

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
describe('the drawer footer', () => {
  it('says who is signed in and offers no Logout under every tab', async () => {
    await mountMenu()
    menu.open = true
    await flushPromises()
    const footer = drawer().querySelector('.p-drawer-footer')

    expect(footer.textContent).toContain('Logged in as user')
    expect(footer.querySelector('button')).toBeNull()
  })
})

describe('the drawer', () => {
  it('does not open by itself with no workspace focused', async () => {
    await mountMenu()

    expect(menu.open).toBe(false)
    expect(drawer()).toBeNull()
  })

  it('holds Notifications, Settings and About, and no Workspaces tab', async () => {
    await mountMenu()
    menu.open = true
    await flushPromises()

    const tabs = [...drawer().querySelectorAll('[role="tab"]')]
    expect(tabs).toHaveLength(3)
    expect(menu.tab).toBe('notifications')
  })

  it('leaves the top bar without a Home button', async () => {
    await mountMenu({ workspace: { workspace_name: 'Workspace 1' } })

    const icons = wrapper.findAll('menu.breadcrum .p-button-icon').map((icon) => icon.classes())
    expect(icons.some((classes) => classes.includes('ph-house'))).toBe(false)
  })

  it('closes from its X and on Esc with no workspace focused', async () => {
    await mountMenu()
    menu.open = true
    await flushPromises()

    closeButton().click()
    await flushPromises()
    expect(menu.open).toBe(false)

    menu.open = true
    await flushPromises()
    await pressEscape()
    expect(menu.open).toBe(false)
  })

  // Esc that dismisses a dialog opened from the drawer reaches the drawer's
  // keydown listener too: that is not a close of the drawer.
  it('stays open on Esc that dismisses a dialog opened from a pane', async () => {
    await mountMenu()
    menu.open = true
    menu.tab = 'settings'
    await flushPromises()
    reactive(settingsDialog).open = true
    await flushPromises()
    expect(document.body.querySelector('.p-dialog-mask')).not.toBeNull()

    await pressEscape()

    expect(menu.open).toBe(true)
    expect(menu.tab).toBe('settings')
  })
})
