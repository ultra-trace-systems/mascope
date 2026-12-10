import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount } from '@vue/test-utils'

// The previous/next batch arrows, on the real batch store and the real batch
// table config. No BatchTable is mounted in any of these cases: the pane takes
// it away while a batch is focused, which is when the arrows show.

const mocks = vi.hoisted(() => ({ app: null, get: null, handlers: new Map() }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ user: { user_id: 1 } }) }))
vi.mock('@/stores/data/modules/dataset', () => ({ useDataset: () => ({ focusedId: 'ds-1' }) }))
vi.mock('@/stores/data/modules/workspace', () => ({ workspaceIcon: () => '' }))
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
  ...(await import('@/lib/panes/PaneBrowserSample/stores/batchTableConfig')),
  BatchContextMenu: true,
  DatasetContextMenu: true,
  DialogPasteIntoNew: true,
  useBatchContextMenu: () => ({}),
  useDatasetContextMenu: () => ({})
}))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/state.js', () => ({
  useSidebarMenu: () => ({ open: false, tab: 'workspaces' })
}))
const pane = vi.hoisted(() => ({ default: { template: '<div><slot /></div>' } }))
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/WorkspacePane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/UserSettingsPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationPane.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/NotificationOverlay.vue', () => pane)
vi.mock('@/lib/toolbars/ToolbarAppFilters/SidebarMenu/AboutPane.vue', () => pane)

import SidebarMenu from '@/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue'
import { useBatchTableConfig } from '@/lib/panes/PaneBrowserSample/stores/batchTableConfig'
import { useBatch } from '@/stores/data/modules/batch'

const batch = (id, name, status = 'ready') => ({
  sample_batch_id: id,
  sample_batch_name: name,
  dataset_id: 'ds-1',
  status
})

let pinia
let wrapper
let batches

// A page load with one batch focused, restored from storage as a reload does.
const open = async (focusedId, records) => {
  localStorage.setItem('module[batch]', JSON.stringify([focusedId]))
  mocks.get.mockResolvedValue(records)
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
    expect(tip('right')).toBe("This is the last batch in the table's order")

    await arrow('left').trigger('click')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('c')
    expect(enabled()).toEqual([false, true])
    expect(tip('left')).toBe("This is the first batch in the table's order")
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

  it('step through the rows the search leaves, in the order of the sort', async () => {
    await open('x2', [
      batch('x10', 'Set X 10'),
      batch('y3', 'Set Y 3'),
      batch('x2', 'Set X 2'),
      batch('x1', 'Set X 1')
    ])
    const { config } = useBatchTableConfig()
    config.filters.global.value = 'set x'
    config.sortOrder = 1
    await nextTick()

    expect(enabled()).toEqual([true, true])
    await arrow('right').trigger('click')
    expect(batches.focusedId).toBe('x10')
    expect(enabled()).toEqual([true, false])

    await arrow('left').trigger('click')
    await arrow('left').trigger('click')
    expect(batches.focusedId).toBe('x1')
    expect(enabled()).toEqual([false, true])
  })

  it('lead from a batch the search hides to the first row it leaves', async () => {
    await open('b', ABC())
    const { config } = useBatchTableConfig()
    config.filters.global.value = 'c'
    await nextTick()
    expect(enabled()).toEqual([false, true])

    await arrow('right').trigger('click')
    expect(batches.focusedId).toBe('c')
    expect(enabled()).toEqual([false, false])
  })

  it('are both off when the search leaves no row', async () => {
    await open('b', ABC())
    useBatchTableConfig().config.filters.global.value = 'nothing'
    await nextTick()
    expect(enabled()).toEqual([false, false])
  })
})
