import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount } from '@vue/test-utils'

// The previous/next batch arrows, on the real batch store, in the order the
// sidebar's outline lists a dataset's batches (lib/sidebar/outline.js).

const mocks = vi.hoisted(() => ({ app: null, get: null, handlers: new Map() }))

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
    socket: {
      on: (event, handler) => mocks.handlers.set(event, handler),
      off: vi.fn(),
      addSubscription: vi.fn(),
      removeSubscription: vi.fn()
    }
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

const batch = (id, name, status = 'ready', extra = {}) => ({
  sample_batch_id: id,
  sample_batch_name: name,
  dataset_id: 'ds-1',
  status,
  ...extra
})

let pinia
let wrapper
let batches

// A page load with one batch focused, restored from storage as a reload does.
const open = async (focusedId, records, workspace = { workspace_name: 'Workspace 1' }) => {
  localStorage.setItem('module[batch]', JSON.stringify([focusedId]))
  mocks.get.mockResolvedValue(records)
  batches = useBatch()
  mocks.app = reactive({
    data: {
      batch: batches,
      dataset: { focusedId: 'ds-1', focused: { dataset_name: 'Dataset 1' }, unfocus: vi.fn() },
      sample: { unfocus: vi.fn() },
      workspace: { focused: workspace }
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
    global: {
      directives: { tooltip: (el, { value }) => (el.dataset.tip = value ?? '') },
      stubs: {
        Button: {
          props: ['icon', 'label', 'disabled'],
          template: '<button :disabled="disabled" :data-icon="icon">{{ label }}</button>'
        },
        Drawer: true,
        Tabs: true,
        ContextMenu: true
      }
    }
  })
}

const arrow = (side) => wrapper.get(`[data-icon="pi pi-arrow-${side}"]`)
// The tooltip is on the wrapper around the arrow, which still gets a hover
// when the arrow is disabled.
const tip = (side) => arrow(side).element.closest('.arrow-wrap').dataset.tip
const enabled = () => ['left', 'right'].map((side) => arrow(side).element.disabled === false)

let events = 0
const fire = async (operation, record) => {
  mocks.handlers.get(`batch_${operation}`)({
    event_id: `evt-${++events}`,
    timestamp: '2026-12-01T00:00:00Z',
    operation,
    record_id: record.sample_batch_id,
    record
  })
  await nextTick()
}

beforeEach(() => {
  localStorage.clear()
  mocks.handlers.clear()
  mocks.get = vi.fn()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  pinia = createPinia()
  setActivePinia(pinia)
})

afterEach(() => {
  wrapper?.unmount()
  disposePinia(pinia)
  vi.restoreAllMocks()
})

// When a batch's first sample was measured.
const at = (time) => ({ first_sample_datetime_utc: time })

// The list's default order is by name, descending: C, B, A.
const ABC = () => [batch('a', 'A'), batch('b', 'B'), batch('c', 'C')]

describe('the previous and next batch arrows', () => {
  it('are enabled as the list allows after a reload, and name the neighbours or say why not', async () => {
    await open('b', ABC())
    expect(enabled()).toEqual([true, true])
    expect(tip('left')).toBe('Previous batch: C')
    expect(tip('right')).toBe('Next batch: A')

    await arrow('right').trigger('click')
    expect(batches.focusedId).toBe('a')
    expect(enabled()).toEqual([true, false])
    expect(tip('right')).toBe("This is the last batch in the sidebar's order")

    await arrow('left').trigger('click')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('c')
    expect(enabled()).toEqual([false, true])
    expect(tip('left')).toBe("This is the first batch in the sidebar's order")
  })

  it.each([
    ['left', 'c', 'C'],
    ['right', 'a', 'A']
  ])('step %s onto a batch as its last update left it', async (side, id, name) => {
    await open('b', ABC())
    await fire('updated', batch(id, name, 'rematch'))

    await arrow(side).trigger('click')
    expect(batches.focusedId).toBe(id)
    expect(batches.focused.status).toBe('rematch')
    expect(batches.focused).toBe(batches.list.find((b) => b.sample_batch_id === id))
  })

  // A reload swaps the focused record inside the list in place, which the
  // derived list is not told of; the store's own lookup reads it all the same.
  it('step back onto the record the last reload read', async () => {
    await open('b', ABC())
    expect(enabled()).toEqual([true, true])
    mocks.get.mockImplementation(async (url) =>
      url === '/sample/batches' ? ABC() : batch('b', 'B', 'rematch')
    )
    await mocks.handlers.get('batch_reload')({ event_id: 'reload', operation: 'reload' })
    await vi.waitFor(() => expect(batches.focused.status).toBe('rematch'))

    await arrow('right').trigger('click')
    expect(batches.focusedId).toBe('a')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('b')
    expect(batches.focused.status).toBe('rematch')
  })

  it('step onto a batch created since, and past one deleted', async () => {
    await open('b', ABC())
    await fire('created', batch('bb', 'BB'))
    await fire('deleted', batch('a', 'A'))
    expect(enabled()).toEqual([true, false])

    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('bb')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('c')
  })

  // By name, descending, as the outline lists them, with a number in a name
  // read as a number: 10 after 2. Not by time, which here runs the other way.
  it('step through the batches in the order the outline lists them', async () => {
    await open('x2', [
      batch('x10', 'Set X 10', 'ready', at('2026-08-12T10:00:00')),
      batch('y3', 'Set Y 3', 'ready', at('2026-08-11T10:00:00')),
      batch('x2', 'Set X 2', 'ready', at('2026-08-13T10:00:00')),
      batch('x1', 'Set X 1', 'ready', at('2026-08-14T10:00:00'))
    ])

    expect(tip('left')).toBe('Previous batch: Set X 10')
    expect(tip('right')).toBe('Next batch: Set X 1')
    await arrow('left').trigger('click')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('y3')
    expect(enabled()).toEqual([false, true])
  })

  // An acquisition workspace's outline lists the batches by month, and in a
  // month by time, newest first: two batches of one day whose names sort the
  // other way round are stepped through as the outline shows them.
  it('step by month and time in an acquisition workspace, as its outline lists them', async () => {
    await open(
      'early',
      [
        batch('early', 'Alpha', 'ready', at('2026-08-11T09:00:00')),
        batch('late', 'Beta', 'ready', at('2026-08-11T15:00:00')),
        batch('july', 'Zulu', 'ready', at('2026-07-30T10:00:00'))
      ],
      { workspace_name: 'Acquisitions X', is_system: true }
    )

    expect(tip('left')).toBe('Previous batch: Beta')
    expect(tip('right')).toBe('Next batch: Zulu')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('late')
    expect(enabled()).toEqual([false, true])
    expect(tip('left')).toBe("This is the first batch in the sidebar's order")
  })
})
