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
// The layout without peak assignment: the chain below the sample is the
// Targets view's (SidebarMenu/locationChain.js).
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))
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
import { useSplit } from '@/stores/ui/split'
import { useSidebarMenu } from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js'

let pinia
let wrapper
let menu

const mountMenu = async ({
  workspace = null,
  dataset = null,
  batch = null,
  samples = [],
  destination = null
} = {}) => {
  mocks.app = reactive({
    data: {
      batch: {
        focused: batch,
        focusedId: batch?.sample_batch_id ?? null,
        list: batch ? [batch] : [],
        unfocus: vi.fn()
      },
      dataset: { focused: dataset, focusedId: dataset?.dataset_id ?? null, unfocus: vi.fn() },
      sample: { selected: samples, unfocus: vi.fn() },
      workspace: { focused: workspace }
    },
    auth: { user: { username: 'user' }, logout: vi.fn() },
    ui: {
      destination: {
        active: destination,
        home: vi.fn(() => (mocks.app.ui.destination.active = null))
      },
      split: useSplit(),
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

  it("is as wide as the dashboard's left column", async () => {
    localStorage.setItem('mascope-dashboard-split', '[30,70]')
    await mountMenu()
    menu.open = true
    await flushPromises()
    expect(drawer().style.width).toBe('calc(30vw + 1rem)')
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

// The breadcrumb's root says where the person is. Raw files and Recent take
// the main area, so while one is open the breadcrumb names it first; the open
// batch's chain follows it, dimmed, the way back to it in one click. The
// arrows are back with the batch.
describe('the breadcrumb', () => {
  const chain = {
    workspace: { workspace_name: 'Workspace 1' },
    dataset: { dataset_id: 'd1', dataset_name: 'Dataset 1' },
    batch: { sample_batch_id: 'b1', sample_batch_name: 'Batch 1', dataset_id: 'd1' }
  }
  const crumbs = () => wrapper.find('menu.breadcrum')
  const crumb = (name) =>
    crumbs()
      .findAll('button')
      .find((b) => b.text() === name)
  // What the breadcrumb says, piece by piece: the arrows say nothing.
  const said = () =>
    crumbs()
      .findAll('.destination-crumb, .behind-separator, button')
      .map((piece) => piece.text())
      .filter(Boolean)
  const destination = () => mocks.app.ui.destination

  it.each([
    ['raw-files', 'Raw files'],
    ['recent', 'Recent']
  ])('names %s first, the batch behind it dimmed, and no arrows', async (key, label) => {
    await mountMenu({ ...chain, destination: key })

    expect(said()).toEqual([label, '·', 'Workspace 1', 'Dataset 1', 'Batch 1'])
    expect(crumbs().find('[aria-current="page"]').text()).toBe(label)
    expect(crumbs().find('.chain').classes()).toContain('behind')
    expect(crumbs().find('[aria-label="Previous batch"]').exists()).toBe(false)
    expect(crumbs().find('[aria-label="Next batch"]').exists()).toBe(false)

    destination().active = null
    await flushPromises()
    expect(said()).toEqual(['Workspace 1', 'Dataset 1', 'Batch 1'])
    expect(crumbs().find('.chain').classes()).not.toContain('behind')
    expect(crumbs().find('[aria-label="Previous batch"]').exists()).toBe(true)
    expect(crumbs().find('[aria-label="Next batch"]').exists()).toBe(true)
    expect(crumbs().find('[aria-current="page"]').exists()).toBe(false)
  })

  it('names a destination alone with no workspace open', async () => {
    await mountMenu({ destination: 'recent' })

    expect(crumbs().text()).toBe('Recent')
  })

  // The batch's crumb goes back to the batch as it was left: the sample open
  // in it stays open.
  it("goes back to the batch from the batch's crumb", async () => {
    await mountMenu({ ...chain, destination: 'raw-files' })

    await crumb('Batch 1').trigger('click')

    expect(destination().home).toHaveBeenCalledOnce()
    expect(destination().active).toBeNull()
    expect(mocks.app.data.sample.unfocus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.unfocus).not.toHaveBeenCalled()
  })

  // The dataset's and the workspace's crumbs go to their level, as they do in
  // the batch view, and leave the destination for it.
  it.each([
    ['Dataset 1', 'batch'],
    ['Workspace 1', 'dataset']
  ])('leaves for its level from the crumb %s', async (name, level) => {
    await mountMenu({ ...chain, destination: 'recent' })

    await crumb(name).trigger('click')

    expect(destination().home).toHaveBeenCalledOnce()
    expect(destination().active).toBeNull()
    expect(mocks.app.data[level].unfocus).toHaveBeenCalledOnce()
  })

  // In the batch view the batch's crumb goes up from the open sample.
  it("goes up from the sample on the batch's crumb in the batch view", async () => {
    await mountMenu({
      ...chain,
      samples: [{ sample_item_id: 's1', sample_item_name: 'Sample 1' }]
    })

    await crumb('Batch 1').trigger('click')

    expect(mocks.app.data.sample.unfocus).toHaveBeenCalledOnce()
    expect(destination().home).not.toHaveBeenCalled()
  })
})
