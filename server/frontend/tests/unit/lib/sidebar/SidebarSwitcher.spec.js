import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

// The workspace switcher at the sidebar's top: the open workspace by name, and
// a list of every workspace to switch to, with what the drawer's Workspaces
// tab offered - create one, and on a right-click its members, edit, delete.
// PrimeVue's own Popover and Listbox.

const mocks = vi.hoisted(() => ({ app: null, menuShow: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/lib/dialogs', () => ({
  DialogWorkspaceOp: {
    props: ['action', 'workspace'],
    template:
      '<div class="op-dialog" :data-action="action" :data-workspace="workspace?.workspace_id" />'
  },
  DialogWorkspaceMembership: {
    props: ['visible', 'workspace'],
    template: '<div class="members-dialog" :data-visible="visible" />'
  }
}))

import SidebarSwitcher from '@/lib/sidebar/SidebarSwitcher.vue'

const WORKSPACES = [
  { workspace_id: 'w1', workspace_name: 'Lab', is_system: false, is_member: true },
  { workspace_id: 'w2', workspace_name: 'Acquisitions X', is_system: true, is_member: true }
]

let wrapper

const setup = async ({ focused = WORKSPACES[0], compact = false } = {}) => {
  mocks.app = reactive({
    data: { workspace: { list: WORKSPACES, focused } },
    ui: { destination: { active: 'raw-files', home: vi.fn() } }
  })
  wrapper = mount(SidebarSwitcher, {
    props: { compact },
    attachTo: document.body,
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: {} },
      stubs: {
        ContextMenu: {
          template: '<div class="context-menu" />',
          methods: {
            show(event) {
              mocks.menuShow(event)
            }
          }
        }
      }
    }
  })
  await flushPromises()
}

const openList = async () => {
  await wrapper.find('.switcher-button').trigger('click')
  await flushPromises()
}
const options = () => [...document.body.querySelectorAll('[role="option"]')]

beforeEach(() => {
  mocks.menuShow = vi.fn()
})
afterEach(() => {
  wrapper?.unmount()
  document.body.innerHTML = ''
})

describe('the workspace switcher', () => {
  it('names the open workspace, or asks for one', async () => {
    await setup()
    expect(wrapper.find('.switcher-name').text()).toBe('Lab')

    wrapper.unmount()
    await setup({ focused: null })
    expect(wrapper.find('.switcher-name').text()).toBe('Choose a workspace')
  })

  it('is its icon alone on the rail, named for assistive technology', async () => {
    await setup({ compact: true })

    expect(wrapper.find('.switcher-name').exists()).toBe(false)
    expect(wrapper.find('.switcher-button').attributes('aria-label')).toBe('Workspace: Lab')
  })

  it('lists the workspaces, and opens the one picked', async () => {
    await setup()
    await openList()

    expect(options().map((option) => option.textContent.trim())).toEqual(['Lab', 'Acquisitions X'])
    options()[1].click()
    await flushPromises()

    expect(mocks.app.data.workspace.focused).toEqual(WORKSPACES[1])
    expect(mocks.app.ui.destination.home).toHaveBeenCalled()
    expect(options()).toEqual([])
  })

  it('creates a workspace', async () => {
    await setup()
    await openList()

    const create = [...document.body.querySelectorAll('button')].find((button) =>
      button.textContent.includes('Create workspace')
    )
    create.click()
    await flushPromises()

    expect(wrapper.find('.op-dialog').attributes('data-action')).toBe('create')
  })

  it("opens a workspace's menu on a right-click, for that workspace", async () => {
    await setup()
    await openList()

    options()[1]
      .querySelector('.workspace-option')
      .dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))
    await flushPromises()

    expect(mocks.menuShow).toHaveBeenCalled()
    expect(wrapper.find('.op-dialog').attributes('data-workspace')).toBe('w2')
  })
})
