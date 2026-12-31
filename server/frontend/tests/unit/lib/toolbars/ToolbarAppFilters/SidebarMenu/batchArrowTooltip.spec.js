import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Tooltip from 'primevue/tooltip'

// The previous/next batch arrows' tooltips, with PrimeVue's own Button and
// tooltip directive: what is asserted is what the directive draws into the
// document after a step with the pointer left on the arrow.

const mocks = vi.hoisted(() => ({ app: null, get: null }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: { user_id: 1 } }) }))
// The layout without peak assignment: the chain below the sample is the
// Targets view's (SidebarMenu/locationChain.js).
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))
vi.mock('@/stores/data/modules/dataset', () => ({ useDataset: () => ({ focusedId: 'ds-1' }) }))
vi.mock('@/stores/data/modules/workspace', async (importOriginal) => ({
  ...(await importOriginal()),
  workspaceIcon: () => ''
}))
vi.mock('@/api', () => ({
  api: {
    http: { get: (...args) => mocks.get(...args) },
    socket: { on: vi.fn(), off: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))

// The rest of the menu around the arrows.
vi.mock('@/lib/dialogs', () => ({ DialogWorkspaceOp: true, DialogWorkspaceMembership: true }))
vi.mock('@/lib/panes', async () => ({
  BatchContextMenu: true,
  DatasetContextMenu: true,
  DialogPasteIntoNew: true,
  useBatchContextMenu: () => ({}),
  useDatasetContextMenu: () => ({})
}))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js', () => ({
  useSidebarMenu: () => ({ open: false, tab: 'notifications' })
}))
const pane = vi.hoisted(() => ({ default: { template: '<div><slot /></div>' } }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/UserSettingsPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/AboutPane.vue', () => pane)

import SidebarMenu from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue'
import { useBatch } from '@/stores/data/modules/batch'

const batch = (id, name) => ({
  sample_batch_id: id,
  sample_batch_name: name,
  dataset_id: 'ds-1',
  status: 'ready'
})

let pinia
let wrapper
let batches

// The list's default order is by name, descending: C, B, A.
const open = async (focusedId) => {
  localStorage.setItem('module[batch]', JSON.stringify([focusedId]))
  mocks.get.mockResolvedValue([batch('a', 'A'), batch('b', 'B'), batch('c', 'C')])
  batches = useBatch()
  mocks.app = reactive({
    data: {
      batch: batches,
      dataset: { focusedId: 'ds-1', focused: { dataset_name: 'Dataset 1' }, unfocus: vi.fn() },
      sample: { unfocus: vi.fn() },
      workspace: { focused: { workspace_name: 'Workspace 1' } }
    },
    auth: { user: { username: 'user' }, logout: vi.fn() },
    ui: {
      destination: { active: null },
      split: { left: 30 },
      help: { set: vi.fn() },
      notification: { clearRecentBadge: vi.fn() }
    }
  })
  await batches.load('initialization')
  expect(batches.focusedId).toBe(focusedId)

  wrapper = mount(SidebarMenu, {
    attachTo: document.body,
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: Tooltip },
      stubs: { Drawer: true, Tabs: true, ContextMenu: true }
    }
  })
}

const arrow = (side) => wrapper.get(`button:has(.pi-arrow-${side})`)
// What the pointer is over: the wrapper that carries the arrow's tooltip.
const hoverTarget = (side) => arrow(side).element.closest('.arrow-wrap') ?? arrow(side).element

// The directive shows and hides on zero-delay timers.
const settle = async () => {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
}
const tooltips = () =>
  [...document.body.querySelectorAll('[role="tooltip"]')].map((node) => node.textContent.trim())

const hover = async (side) => {
  hoverTarget(side).dispatchEvent(new MouseEvent('mouseenter'))
  await settle()
}

// A step with the pointer left on the arrow, which a hover reached just
// before the click.
const stepWithPointerOn = async (side) => {
  hoverTarget(side).dispatchEvent(new MouseEvent('mouseenter'))
  await arrow(side).trigger('click')
  await settle()
}

beforeEach(() => {
  localStorage.clear()
  mocks.get = vi.fn()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  pinia = createPinia()
  setActivePinia(pinia)
})

afterEach(() => {
  wrapper?.unmount()
  document.body.innerHTML = ''
  disposePinia(pinia)
  vi.restoreAllMocks()
})

describe('the batch arrows tooltips', () => {
  it('name the batch each arrow steps to', async () => {
    await open('b')
    await hover('right')
    expect(tooltips()).toEqual(['Next batch: A'])
    hoverTarget('right').dispatchEvent(new MouseEvent('mouseleave'))
    await settle()
    await hover('left')
    expect(tooltips()).toEqual(['Previous batch: C'])
  })

  it.each([
    ['right', 'a', 'A', "This is the last batch in the sidebar's order"],
    ['left', 'c', 'C', "This is the first batch in the sidebar's order"]
  ])(
    'leave no tooltip naming the batch opened by a step %s onto the end, then give the reason',
    async (side, id, name, reason) => {
      await open('b')
      await hover(side)
      await stepWithPointerOn(side)
      expect(batches.focusedId).toBe(id)
      expect(arrow(side).element.disabled).toBe(true)
      expect(tooltips().filter((text) => text.includes(name))).toEqual([])
      expect(tooltips()).toEqual([])

      hoverTarget(side).dispatchEvent(new MouseEvent('mouseleave'))
      await settle()
      await hover(side)
      expect(tooltips()).toEqual([reason])
    }
  )

  it.each([
    ['right', 'c', 'B', 'Next batch: A'],
    ['left', 'a', 'B', 'Previous batch: C']
  ])(
    'show the new target or nothing after a step %s in the middle of the list',
    async (side, from, opened, then) => {
      await open(from)
      await hover(side)
      await stepWithPointerOn(side)
      expect(batches.focusedId).toBe('b')
      expect(tooltips().filter((text) => text.includes(opened))).toEqual([])
      expect(tooltips().every((text) => text === then)).toBe(true)

      await hover(side)
      expect(tooltips()).toEqual([then])
    }
  )

  // The directive draws on a zero-delay timer, and an update to an empty
  // value unbinds its events without cancelling a show still pending: that
  // show then draws the old text after the update, naming the batch now open,
  // with nothing bound to take it away. Here the target changes as the
  // pointer enters the arrow.
  it.each([
    ['right', 'a', 'A'],
    ['left', 'c', 'C']
  ])(
    'draw nothing stale when the %s arrow target changes while its show is pending',
    async (side, id, name) => {
      await open('b')
      hoverTarget(side).dispatchEvent(new MouseEvent('mouseenter'))
      batches.focus({ sample_batch_id: id })
      await settle()
      expect(batches.focusedId).toBe(id)
      expect(tooltips().filter((text) => text.includes(name))).toEqual([])
    }
  )

  it.each([
    ['a', 'right', 'left', "This is the last batch in the sidebar's order"],
    ['c', 'left', 'right', "This is the first batch in the sidebar's order"]
  ])(
    'describe a disabled arrow by its reason, for a reader the tooltip never reaches (on %s)',
    async (focused, off, on, text) => {
      await open(focused)
      const disabled = arrow(off).element
      expect(disabled.disabled).toBe(true)
      const reason = document.getElementById(disabled.getAttribute('aria-describedby'))
      expect(reason.textContent.trim()).toBe(text)
      expect(arrow(on).attributes('aria-describedby')).toBeUndefined()
      expect(arrow('left').attributes('aria-label')).toBe('Previous batch')
      expect(arrow('right').attributes('aria-label')).toBe('Next batch')
    }
  )

  it('keep the focus on the arrow after Enter, while it has a target', async () => {
    await open('c')
    const right = arrow('right').element
    right.focus()
    // Enter on a focused button is a click on it.
    await arrow('right').trigger('keydown', { key: 'Enter' })
    await arrow('right').trigger('click')
    await settle()
    expect(batches.focusedId).toBe('b')
    expect(arrow('right').element).toBe(right)
    expect(document.activeElement).toBe(right)
  })
})
