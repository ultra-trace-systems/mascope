import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick, watch } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'

// The sidebar's outline over the selection stores: it marks the focused chain
// from their state, focuses what is clicked, and keeps the open batch on
// screen while another dataset is only opened (docs/dev/ux_review_2026_10.md,
// decision D1). The real outline store; the data stores are stubs that record
// what they are asked. The socket keeps the rooms joined as the app's does,
// in a set, and hands each event to the outline's handler.

const mocks = vi.hoisted(() => ({
  app: null,
  get: null,
  datasetMenu: null,
  batchMenu: null,
  handlers: new Map(),
  rooms: new Set()
}))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({ useAuth: () => ({ onLogin: vi.fn() }) }))
vi.mock('@/api', () => ({
  api: {
    http: { get: (...args) => mocks.get(...args) },
    socket: {
      on: (event, handler) => mocks.handlers.set(event, handler),
      off: (event) => mocks.handlers.delete(event),
      addSubscription: vi.fn((room) => mocks.rooms.add(room)),
      removeSubscription: vi.fn((room) => mocks.rooms.delete(room))
    }
  }
}))
// The Base barrel reaches the app's runtime config; the outline draws two of
// its components.
vi.mock('@/lib/base', async () => ({
  BaseCountBadge: (await import('@/lib/base/BaseCountBadge.vue')).default,
  BaseStatusIcon: {
    props: ['status', 'config', 'onAction', 'tabbable'],
    template:
      '<span class="status" :data-status="status" :tabindex="tabbable === false ? -1 : undefined" @click="onAction()" />'
  }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useDatasetContextMenu: () => mocks.datasetMenu,
  useBatchContextMenu: () => mocks.batchMenu,
  useBatchStatus: () => ({ config: {} })
}))

import SidebarOutline from '@/lib/sidebar/SidebarOutline.vue'
import { api } from '@/api'

// A selection store as the outline reads it: a list, the focused record by id,
// and the calls that change the focus.
const store = (key, list, focusedId = null) =>
  reactive({
    list,
    pending: false,
    focusedId,
    get focused() {
      return this.list.find((record) => record[key] === this.focusedId) ?? null
    },
    focus: vi.fn(function (arg) {
      this.focusedId = arg[key]
    }),
    lazyFocus: vi.fn(),
    unfocus: vi.fn(),
    rematch: vi.fn()
  })

const dataset = (id, name) => ({ dataset_id: id, dataset_name: name })
const batch = (id, name, datasetId, extra = {}) => ({
  sample_batch_id: id,
  sample_batch_name: name,
  dataset_id: datasetId,
  status: 'ready',
  ...extra
})

const USER_WS = { workspace_id: 'w1', workspace_name: 'Lab', is_system: false }
const ACQ_WS = { workspace_id: 'w2', workspace_name: 'Acquisitions X', is_system: true }

let pinia
let wrapper

const setup = async ({
  workspace = USER_WS,
  datasets = [dataset('d1', 'Alpha'), dataset('d2', 'Beta')],
  batches = [batch('b1', 'Run 1', 'd1'), batch('b2', 'Run 2', 'd1')],
  datasetId = 'd1',
  batchId = 'b1'
} = {}) => {
  mocks.app = reactive({
    data: {
      workspace: { focused: workspace, focusedId: workspace?.workspace_id ?? null },
      dataset: store('dataset_id', datasets, datasetId),
      batch: store('sample_batch_id', batches, batchId)
    },
    ui: {
      destination: { active: 'raw-files', home: vi.fn() },
      sidebar: { closeFlyout: vi.fn() }
    }
  })
  wrapper = mount(SidebarOutline, {
    attachTo: document.body,
    global: {
      // The tooltip's text, on the element it is bound to.
      directives: {
        tooltip: (el, { value }) =>
          (el.dataset.tip = typeof value === 'object' ? (value?.value ?? '') : (value ?? ''))
      },
      stubs: {
        Button: {
          props: ['icon', 'ariaLabel', 'disabled'],
          emits: ['click', 'contextmenu'],
          template:
            '<button type="button" :aria-label="ariaLabel" :disabled="disabled" @click="$emit(\'click\', $event)" @contextmenu="$emit(\'contextmenu\', $event)" />'
        }
      }
    }
  })
  await flushPromises()
}

// The name of the node with this label, the node itself (its treeitem), its
// caret, and whether it is open.
const nameOf = (label) => wrapper.findAll('.name').find((name) => name.text() === label)
const node = (label) => nameOf(label)?.element.closest('li')
const caret = (label) =>
  wrapper.findAll('.caret').find((span) => span.element.closest('li') === node(label))
const expanded = (label) => node(label).getAttribute('aria-expanded')
const labelOf = (item) => item.querySelector(':scope > .node-row .node-label').textContent
const current = () => [...document.querySelectorAll('[aria-current="page"]')].map(labelOf)
const under = (label) => [...node(label).querySelectorAll('.name')].map((name) => name.textContent)

// The server's batches by dataset, as `GET /sample/batches` answers them.
const answer = (byDataset) => {
  mocks.get = vi.fn(async (url, { params }) => byDataset[params.dataset_id] ?? [])
}

// A batch event in a dataset's room, as the server sends it.
let events = 0
const fire = async (operation, record_id, record = null, changed_fields = undefined) => {
  mocks.handlers.get(`batch_${operation}`)({
    event_id: `evt-${++events}`,
    operation,
    record_id,
    record,
    changed_fields
  })
  await nextTick()
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  mocks.handlers.clear()
  mocks.rooms.clear()
  vi.clearAllMocks()
  mocks.get = vi.fn().mockResolvedValue([])
  mocks.datasetMenu = { onClick: vi.fn(), dialog: { op: null } }
  mocks.batchMenu = { onClick: vi.fn(), dialog: { op: null, calibration: false }, row: null }
})

afterEach(() => {
  wrapper?.unmount()
  disposePinia(pinia)
  document.body.innerHTML = ''
})

describe('the outline from the stores', () => {
  it('lists the datasets, the focused one open with its batches', async () => {
    await setup()

    expect(wrapper.findAll('.name').map((name) => name.text())).toEqual([
      'Alpha',
      'Run 2',
      'Run 1',
      'Beta'
    ])
    expect(expanded('Alpha')).toBe('true')
    expect(expanded('Beta')).toBe('false')
  })

  it('marks the focused batch where the app is, and its dataset as the chain', async () => {
    await setup()

    expect(current()).toEqual(['Run 1'])
    expect(node('Run 1').classList).toContain('is-current')
    expect(node('Alpha').classList).toContain('is-chain')
    expect(node('Run 2').classList).not.toContain('is-current')
    expect(node('Beta').classList).not.toContain('is-chain')
  })

  it('marks the dataset itself with no batch open', async () => {
    await setup({ batchId: null })

    expect(current()).toEqual(['Alpha'])
    expect(node('Alpha').classList).toContain('is-current')
  })

  it('follows the focus as the stores move it', async () => {
    await setup()

    mocks.app.data.batch.focusedId = 'b2'
    await nextTick()

    expect(current()).toEqual(['Run 2'])
  })

  // The focused dataset's count sits beside its "+", open or closed; another
  // dataset's batches are listed under it when open, and the outline keeps
  // no current count of one closed.
  it('counts the batches of the focused dataset, open or closed, and of no other', async () => {
    answer({ d2: [batch('b3', 'Run 3', 'd2')] })
    await setup()
    const count = (label) => node(label).querySelector(':scope > .node-row .count-badge')

    expect(count('Alpha').textContent).toContain('2')
    await caret('Alpha').trigger('click')
    expect(count('Alpha').textContent).toContain('2')

    await caret('Beta').trigger('click')
    await flushPromises()
    expect(nameOf('Run 3')).toBeTruthy()
    expect(count('Beta')).toBeNull()
  })

  // A batch's status gives way to its name: it sits with the name in the box
  // that leaves it out when both do not fit. A dataset's count and "+" do not.
  // Out of sight, Tab must not stop on it: it is out of the tab order, its
  // actions in the batch's menu.
  it("lets a batch's status give way to its name, and nothing of a dataset's", async () => {
    await setup()

    expect(node('Run 1').querySelector('.node-main.end-yields .status')).not.toBeNull()
    expect(node('Run 1').querySelector('.status').getAttribute('tabindex')).toBe('-1')
    expect(node('Run 1').querySelectorAll('.status')).toHaveLength(1)
    expect(node('Alpha').querySelector(':scope > .node-row > .node-main.end-yields')).toBeNull()
    expect(
      node('Alpha').querySelector(':scope > .node-row > .node-end .count-badge')
    ).not.toBeNull()
  })

  // A right-click opens the level's menu where the pointer is: the name's
  // tooltip, shown or due, is put away, as the pointer leaving would.
  it("puts the name's tooltip away on a right-click", async () => {
    await setup()
    const left = vi.fn()
    nameOf('Run 2').element.addEventListener('mouseleave', left)

    node('Run 2')
      .querySelector('.node-row')
      .dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))

    expect(left).toHaveBeenCalledTimes(1)
    expect(mocks.batchMenu.onClick).toHaveBeenCalled()
  })

  it("draws each batch's status", async () => {
    await setup({ batches: [batch('b1', 'Run 1', 'd1', { status: 'rematch' })] })

    expect(node('Run 1').querySelector('.status').dataset.status).toBe('rematch')
  })

  it('says a dataset has no batches, and a workspace no datasets', async () => {
    await setup({ batches: [], batchId: null })
    expect(wrapper.text()).toContain('No batches yet.')

    wrapper.unmount()
    await setup({ datasets: [], batches: [], datasetId: null, batchId: null })
    expect(wrapper.text()).toContain('No datasets yet.')
  })
})

describe('a click in the outline', () => {
  it('on a batch focuses it, and brings the batch back to the main area', async () => {
    await setup()

    await nameOf('Run 2').trigger('click')

    expect(mocks.app.data.batch.focus).toHaveBeenCalledWith({ sample_batch_id: 'b2' })
    expect(mocks.app.ui.destination.home).toHaveBeenCalled()
    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
  })

  // The open batch's ledger stays on screen until a batch is picked: the
  // dataset is opened, and its batches read for the outline alone.
  it('on another dataset opens it and leaves the open batch focused', async () => {
    mocks.get = vi.fn().mockResolvedValue([batch('b3', 'Run 3', 'd2')])
    await setup()

    await nameOf('Beta').trigger('click')
    await flushPromises()

    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.unfocus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.focusedId).toBe('b1')
    expect(mocks.get).toHaveBeenCalledWith('/sample/batches', {
      params: { dataset_id: 'd2' },
      use: 'read',
      type: 'load_batches'
    })
    expect(expanded('Beta')).toBe('true')
    expect(nameOf('Run 3')).toBeTruthy()
    expect(current()).toEqual(['Run 1'])
    // A click in the outline is a step to the workspace's batches: the main
    // area leaves Raw files or Recent.
    expect(mocks.app.ui.destination.home).toHaveBeenCalled()
  })

  // Picked there, the batch is focused the way a shared link focuses it: once
  // the dataset's batches have loaded into the batch store.
  it('on a batch of another dataset focuses that dataset and queues the batch', async () => {
    mocks.get = vi.fn().mockResolvedValue([batch('b3', 'Run 3', 'd2')])
    await setup()
    await nameOf('Beta').trigger('click')
    await flushPromises()

    await nameOf('Run 3').trigger('click')

    expect(mocks.app.data.batch.lazyFocus).toHaveBeenCalledWith({ sample_batch_id: 'b3' })
    expect(mocks.app.data.dataset.focus).toHaveBeenCalledWith({ dataset_id: 'd2' })
    expect(mocks.app.data.batch.focus).not.toHaveBeenCalled()
    expect(mocks.app.ui.sidebar.closeFlyout).toHaveBeenCalled()
  })

  it('on a dataset with no batch open focuses it', async () => {
    await setup({ batchId: null })

    await nameOf('Beta').trigger('click')

    expect(mocks.app.data.dataset.focus).toHaveBeenCalledWith({ dataset_id: 'd2' })
    expect(mocks.app.ui.destination.home).toHaveBeenCalled()
  })

  // Between the pick and the batch store's load, the store still holds the
  // dataset left; the outline lists each dataset's own batches meanwhile. The
  // dataset left is read again as the outline joins its room, a round trip
  // held open here: until it answers, the list the store had is what shows.
  it('keeps each dataset its own batches while the picked one loads', async () => {
    let land
    mocks.get = vi.fn((url, { params }) =>
      params.dataset_id === 'd1'
        ? new Promise((resolve) => (land = resolve))
        : Promise.resolve([batch('b3', 'Run 3', 'd2')])
    )
    await setup()
    await nameOf('Beta').trigger('click')
    await flushPromises()

    await nameOf('Run 3').trigger('click')
    mocks.app.data.batch.pending = true
    await flushPromises()

    expect(mocks.app.data.dataset.focusedId).toBe('d2')
    expect(land).toBeTypeOf('function')
    expect(under('Beta')).toEqual(['Beta', 'Run 3'])
    expect(under('Alpha')).toEqual(['Alpha', 'Run 2', 'Run 1'])
    expect(node('Alpha').textContent).not.toContain('Loading batches')

    // The store's load lands: the dataset left keeps the batches it had.
    mocks.app.data.batch.list = [batch('b3', 'Run 3', 'd2')]
    mocks.app.data.batch.pending = false
    await nextTick()
    expect(under('Beta')).toEqual(['Beta', 'Run 3'])
    expect(under('Alpha')).toEqual(['Alpha', 'Run 2', 'Run 1'])

    // And the outline's own read of it lands.
    land([batch('b1', 'Run 1', 'd1'), batch('b2', 'Run 2', 'd1'), batch('b7', 'Run 7', 'd1')])
    await flushPromises()
    expect(under('Alpha')).toEqual(['Alpha', 'Run 7', 'Run 2', 'Run 1'])
  })

  // A reload of the open dataset's batches (a socket event, a retry) keeps
  // them listed; an empty list still loading says nothing of the dataset yet.
  it('keeps the open dataset listed while its batches reload', async () => {
    await setup()

    mocks.app.data.batch.pending = true
    await nextTick()
    expect(nameOf('Run 1')).toBeTruthy()
    expect(wrapper.text()).not.toContain('Loading batches')

    mocks.app.data.batch.list = []
    await nextTick()
    expect(wrapper.text()).toContain('Loading batches')
    expect(wrapper.text()).not.toContain('No batches yet.')
  })

  // Of two reads of one dataset's batches, the newer one is what is listed,
  // whichever answers last.
  it('lists the newer of two reads of a dataset', async () => {
    let first
    mocks.get = vi
      .fn()
      .mockImplementationOnce(() => new Promise((resolve) => (first = resolve)))
      .mockResolvedValueOnce([batch('b4', 'Run 4', 'd2')])
    await setup()

    await caret('Beta').trigger('click')
    await caret('Beta').trigger('click')
    await caret('Beta').trigger('click')
    await flushPromises()
    first([batch('b3', 'Run 3', 'd2')])
    await flushPromises()

    expect(nameOf('Run 4')).toBeTruthy()
    expect(nameOf('Run 3')).toBeUndefined()
  })

  it('starts closed in another workspace, but for what it focuses', async () => {
    await setup()
    await caret('Beta').trigger('click')
    expect(expanded('Beta')).toBe('true')

    mocks.app.data.workspace.focusedId = 'w9'
    await nextTick()

    expect(expanded('Beta')).toBe('false')
  })

  it('on a caret opens or closes the node and focuses nothing', async () => {
    await setup()

    await caret('Alpha').trigger('click')
    expect(expanded('Alpha')).toBe('false')
    expect(nameOf('Run 1')).toBeUndefined()

    await caret('Alpha').trigger('click')
    expect(expanded('Alpha')).toBe('true')
    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.focus).not.toHaveBeenCalled()
  })

  it("on a batch's status refreshes its matches, or opens its calibration", async () => {
    await setup({
      batches: [
        batch('b1', 'Run 1', 'd1', { status: 'rematch' }),
        batch('b2', 'Run 2', 'd1', { status: 'recalibrate' })
      ]
    })

    node('Run 1').querySelector('.status').click()
    expect(mocks.app.data.batch.rematch).toHaveBeenCalledWith({ sample_batch_id: 'b1' })

    node('Run 2').querySelector('.status').click()
    expect(mocks.batchMenu.row.sample_batch_id).toBe('b2')
    expect(mocks.batchMenu.dialog.calibration).toBe(true)
  })
})

// A dataset the batch store does not hold is listed from the outline's own
// read. Its batch events reach this tab only in the dataset's socket room,
// which the dataset store joins for the focused dataset alone.
describe('the batches of a dataset not focused', () => {
  const D1 = () => [batch('b1', 'Run 1', 'd1'), batch('b2', 'Run 2', 'd1')]
  const D2 = () => [batch('b3', 'Run 3', 'd2'), batch('b4', 'Run 4', 'd2')]

  const browseBeta = async () => {
    answer({ d1: D1(), d2: D2() })
    await setup()
    await nameOf('Beta').trigger('click')
    await flushPromises()
  }

  it("follow the dataset's room: a rename, a status, a delete, a batch made or moved in", async () => {
    await browseBeta()
    expect(api.socket.addSubscription).toHaveBeenCalledWith('d2')
    expect(under('Beta')).toEqual(['Beta', 'Run 4', 'Run 3'])

    await fire('updated', 'b3', { ...batch('b3', 'Run 3b', 'd2'), status: 'ready' })
    expect(under('Beta')).toEqual(['Beta', 'Run 4', 'Run 3b'])

    await fire('updated', 'b4', { status: 'processing' }, ['status'])
    expect(node('Run 4').querySelector('.status').dataset.status).toBe('processing')
    expect(nameOf('Run 4')).toBeTruthy()

    await fire('deleted', 'b3')
    expect(under('Beta')).toEqual(['Beta', 'Run 4'])

    await fire('created', 'b5', batch('b5', 'Run 5', 'd2'))
    await fire('created', 'b6', batch('b6', 'Run 6', 'd9'))
    expect(under('Beta')).toEqual(['Beta', 'Run 5', 'Run 4'])
    expect(nameOf('Run 6')).toBeUndefined()

    // An event told twice changes nothing more.
    await fire('created', 'b5', batch('b5', 'Run 5', 'd2'))
    expect(under('Beta')).toEqual(['Beta', 'Run 5', 'Run 4'])
  })

  it('read a dataset once as it opens, not again as another one opens', async () => {
    answer({ d1: D1(), d2: D2(), d3: [] })
    await setup({
      datasets: [dataset('d1', 'Alpha'), dataset('d2', 'Beta'), dataset('d3', 'Gamma')]
    })

    await caret('Beta').trigger('click')
    await caret('Gamma').trigger('click')
    await flushPromises()

    const reads = (id) => mocks.get.mock.calls.filter(([, { params }]) => params.dataset_id === id)
    expect(reads('d2')).toHaveLength(1)
    expect(reads('d3')).toHaveLength(1)
    expect([...mocks.rooms].sort()).toEqual(['d2', 'd3'])
  })

  it('leave the room of a dataset closed, and read it again as it opens', async () => {
    await browseBeta()

    await caret('Beta').trigger('click')
    expect(mocks.rooms.has('d2')).toBe(false)

    answer({ d1: D1(), d2: [batch('b3', 'Run 3', 'd2')] })
    await caret('Beta').trigger('click')
    await flushPromises()
    expect(mocks.rooms.has('d2')).toBe(true)
    expect(under('Beta')).toEqual(['Beta', 'Run 3'])
  })

  // The dataset store holds the focused dataset's room, and leaves it as the
  // focus moves on. The outline never leaves that room, and joins the room of
  // the dataset left only once the store has left it: here a store whose
  // watcher Vue runs after the outline's, as it does one made by a component
  // set up later.
  it('hold the room of the dataset the focus left, and leave the focused one to its store', async () => {
    await browseBeta()
    mocks.rooms.add('d1')
    const datasetStore = mount({
      setup() {
        watch(
          () => mocks.app.data.dataset.focusedId,
          (next, prev) => {
            api.socket.removeSubscription(prev)
            api.socket.addSubscription(next)
          }
        )
        return () => null
      }
    })
    mocks.get.mockClear()

    await nameOf('Run 3').trigger('click')
    await flushPromises()

    expect(mocks.app.data.dataset.focusedId).toBe('d2')
    expect([...mocks.rooms].sort()).toEqual(['d1', 'd2'])
    expect(api.socket.removeSubscription).not.toHaveBeenCalledWith('d2')
    datasetStore.unmount()
    // The dataset left is read again: what happened between the store
    // leaving its room and the outline joining it reached nobody.
    expect(mocks.get).toHaveBeenCalledWith(
      '/sample/batches',
      expect.objectContaining({
        params: { dataset_id: 'd1' }
      })
    )
  })

  // A dataset deleted, or moved to another workspace, leaves the list and the
  // focus in one step, and the server refuses to read it from then on: the
  // outline neither reads it nor joins its room.
  it.each([
    ['another dataset is focused', [dataset('d2', 'Beta')], 'd2'],
    ['it was the last one', [], null]
  ])('neither read nor join the focused dataset deleted, when %s', async (_, list, focusedId) => {
    answer({ d1: D1(), d2: D2() })
    await setup()
    mocks.get.mockClear()

    mocks.app.data.dataset.list = list
    mocks.app.data.dataset.focusedId = focusedId
    await flushPromises()

    expect(mocks.get).not.toHaveBeenCalled()
    expect(api.socket.addSubscription).not.toHaveBeenCalledWith('d1')
    expect(mocks.rooms.has('d1')).toBe(false)
  })

  it('leave the room of an open dataset deleted, and join it again if it comes back', async () => {
    await browseBeta()
    expect(mocks.rooms.has('d2')).toBe(true)
    mocks.get.mockClear()

    mocks.app.data.dataset.list = [dataset('d1', 'Alpha')]
    await flushPromises()
    expect(mocks.rooms.has('d2')).toBe(false)
    expect(mocks.get).not.toHaveBeenCalled()

    // Moved back into the workspace, still open: read again, as it joins.
    answer({ d2: [batch('b5', 'Run 5', 'd2')] })
    mocks.app.data.dataset.list = [dataset('d1', 'Alpha'), dataset('d2', 'Beta')]
    await flushPromises()
    expect(mocks.rooms.has('d2')).toBe(true)
    expect(under('Beta')).toEqual(['Beta', 'Run 5'])
  })

  // Until a dataset's first read lands, the outline has none of its batches
  // to patch: an event in that window passes, and the read is what lists.
  it('let an event pass while the first read of a dataset is out', async () => {
    let land
    mocks.get = vi.fn((url, { params }) =>
      params.dataset_id === 'd2' ? new Promise((resolve) => (land = resolve)) : Promise.resolve([])
    )
    await setup()
    await caret('Beta').trigger('click')
    await flushPromises()
    expect(node('Beta').textContent).toContain('Loading batches')

    await fire('updated', 'b3', { status: 'processing' }, ['status'])
    await fire('created', 'b5', batch('b5', 'Run 5', 'd2'))
    await fire('deleted', 'b4')
    expect(node('Beta').textContent).toContain('Loading batches')

    land(D2())
    await flushPromises()
    expect(under('Beta')).toEqual(['Beta', 'Run 4', 'Run 3'])
  })

  // A dataset the focus leaves while its batches are still loading has no
  // list to keep: it is loading, not empty, until the outline's read lands.
  it('read the dataset left while its batches loaded, rather than call it empty', async () => {
    let land
    mocks.get = vi.fn((url, { params }) =>
      params.dataset_id === 'd1' ? new Promise((resolve) => (land = resolve)) : Promise.resolve([])
    )
    await setup({ batches: [], batchId: null })
    mocks.app.data.batch.pending = true
    await nextTick()

    await nameOf('Beta').trigger('click')
    await nextTick()
    expect(mocks.app.data.dataset.focusedId).toBe('d2')
    expect(node('Alpha').textContent).toContain('Loading batches')
    expect(node('Alpha').textContent).not.toContain('No batches yet.')

    land(D1())
    await flushPromises()
    expect(under('Alpha')).toEqual(['Alpha', 'Run 2', 'Run 1'])
  })
})

describe('the context menus and the "+"', () => {
  const rightClick = (element) =>
    element.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))

  it("open the level's own menu on a dataset and on a batch", async () => {
    await setup()

    rightClick(node('Alpha').querySelector('.node-row'))
    rightClick(node('Run 2').querySelector('.node-row'))

    const [datasetCall] = mocks.datasetMenu.onClick.mock.calls[0]
    expect(datasetCall.data.dataset_id).toBe('d1')
    expect(datasetCall.originalEvent).toBeInstanceOf(MouseEvent)
    const [batchCall] = mocks.batchMenu.onClick.mock.calls[0]
    expect(batchCall.data.sample_batch_id).toBe('b2')
  })

  // The "..." at the end of a name, for whoever does not right-click.
  const menuButton = (subject) => wrapper.find(`button[aria-label="Actions for ${subject}"]`)

  it('open from the "..." of a dataset and of a batch, as a right-click does', async () => {
    await setup()

    await menuButton('dataset Alpha').trigger('click')
    await menuButton('batch Run 2').trigger('click')

    const [datasetCall] = mocks.datasetMenu.onClick.mock.calls[0]
    expect(datasetCall.data.dataset_id).toBe('d1')
    expect(datasetCall.originalEvent.type).toBe('contextmenu')
    const [batchCall] = mocks.batchMenu.onClick.mock.calls[0]
    expect(batchCall.data.sample_batch_id).toBe('b2')
    expect(batchCall.originalEvent.type).toBe('contextmenu')
    // The press neither goes to the node nor is a tab stop of the tree.
    expect(mocks.app.data.batch.focus).not.toHaveBeenCalled()
    expect(menuButton('batch Run 2').element.tabIndex).toBe(-1)
  })

  it('say why a batch being processed has none now', async () => {
    await setup({
      batches: [batch('b1', 'Run 1', 'd1', { status: 'processing' }), batch('b2', 'Run 2', 'd1')]
    })

    expect(menuButton('batch Run 1').element.disabled).toBe(true)
    expect(menuButton('batch Run 1').element.parentElement.dataset.tip).toMatch(/being processed/)
    expect(menuButton('batch Run 2').element.disabled).toBe(false)
  })

  it("open the dataset level's empty-space menu under the datasets", async () => {
    await setup()

    rightClick(wrapper.find('nav.outline').element)

    expect(mocks.datasetMenu.onClick.mock.calls[0][0].data).toBeNull()
  })

  it('create a dataset from the section header', async () => {
    await setup()

    await wrapper.find('button[aria-label="Create dataset"]').trigger('click')

    expect(mocks.datasetMenu.dialog.op).toBe('create')
  })

  // A batch is created in the focused dataset, so its "+" focuses it first;
  // its right-click is the batch level's menu with no row, for the pastes.
  it("create a batch from a dataset's own +, which focuses it", async () => {
    await setup({ batchId: null })
    const plus = wrapper.find('button[aria-label="Create batch in Beta"]')

    await plus.trigger('click')
    expect(mocks.app.data.dataset.focus).toHaveBeenCalledWith({ dataset_id: 'd2' })
    expect(mocks.batchMenu.dialog.op).toBe('create')

    rightClick(plus.element)
    expect(mocks.batchMenu.onClick.mock.calls[0][0].data).toBeNull()
  })
})

describe('an acquisition workspace', () => {
  const at = (time) => ({ first_sample_datetime_utc: time })
  const ACQ_BATCHES = [
    batch('b1', '2026-12-02 Bromide', 'd1', at('2026-12-02T10:00:00')),
    batch('b2', '2026-12-09 Uronium', 'd1', at('2026-12-09T10:00:00')),
    batch('b3', '2026-11-20 Nitrate', 'd1', at('2026-11-20T10:00:00'))
  ]

  it('groups the batches by month, closed but for the focused batch', async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ_BATCHES, batchId: 'b1' })

    expect(expanded('December 2026')).toBe('true')
    expect(expanded('November 2026')).toBe('false')
    expect(nameOf('09 - Uronium')).toBeTruthy()
    expect(nameOf('20 - Nitrate')).toBeUndefined()
    expect(current()).toEqual(['02 - Bromide'])
  })

  // A batch under a month has its menu as one under its dataset has; a month
  // is no record, and has none.
  it('has a "..." on a batch under its month, and none on the month', async () => {
    await setup({
      workspace: ACQ_WS,
      batches: [{ ...ACQ_BATCHES[0], status: 'processing' }, ...ACQ_BATCHES.slice(1)],
      batchId: 'b1'
    })
    const buttons = wrapper.findAll('button[aria-label^="Actions for"]')

    expect(
      buttons
        .map((button) => button.attributes('aria-label'))
        .filter((name) => !name.startsWith('Actions for dataset'))
    ).toEqual(['Actions for batch 2026-12-09 Uronium', 'Actions for batch 2026-12-02 Bromide'])
    const [other, processed] = buttons.filter((button) =>
      button.attributes('aria-label').startsWith('Actions for batch')
    )
    expect(other.element.disabled).toBe(false)
    expect(processed.element.disabled).toBe(true)
  })

  it('opens a month from its name or its caret', async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ_BATCHES, batchId: 'b1' })

    await nameOf('November 2026').trigger('click')
    expect(nameOf('20 - Nitrate')).toBeTruthy()

    await caret('November 2026').trigger('click')
    expect(nameOf('20 - Nitrate')).toBeUndefined()
  })

  // The month says the rest of the date: under it a batch reads by its day
  // and the rest of its name, which tells a day's batches apart, and its
  // tooltip says the whole name. A name not dated in that month is the name.
  it('labels a batch under its month by its day, its whole name in the tooltip', async () => {
    await setup({
      workspace: ACQ_WS,
      batches: [...ACQ_BATCHES, batch('b4', 'Blank run', 'd1', at('2026-12-05T10:00:00'))],
      batchId: 'b1'
    })

    expect(under('December 2026')).toEqual([
      'December 2026',
      '09 - Uronium',
      'Blank run',
      '02 - Bromide'
    ])
    expect(nameOf('02 - Bromide').attributes('data-tip')).toBe('2026-12-02 Bromide')
    expect(nameOf('Blank run').attributes('data-tip')).toBe('Blank run')
    // Its status gives way to that label, as a batch's does in a flat list,
    // and is out of the tab order.
    expect(node('09 - Uronium').querySelector('.node-main.end-yields .status')).not.toBeNull()
    expect(node('09 - Uronium').querySelector('.status').getAttribute('tabindex')).toBe('-1')
  })

  // A month's count says what it holds while closed; open, its batches are
  // listed under it.
  it("counts a month's batches while it is closed", async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ_BATCHES, batchId: 'b1' })
    const count = (label) => node(label).querySelector(':scope > .node-row .count-badge')

    expect(count('November 2026')).not.toBeNull()
    expect(count('November 2026').textContent).toContain('1')
    expect(count('December 2026')).toBeNull()

    await caret('December 2026').trigger('click')
    expect(count('December 2026').textContent).toContain('2')
  })

  // A workspace a person named like one is theirs, not an instrument's.
  it('keeps a user workspace a flat list of batches', async () => {
    await setup({
      workspace: { workspace_id: 'w3', workspace_name: 'Acquisitions copy', is_system: false },
      batches: ACQ_BATCHES,
      batchId: 'b1'
    })

    expect(wrapper.text()).not.toContain('December 2026')
    expect(nameOf('2026-11-20 Nitrate')).toBeTruthy()
  })
})

// The WAI-ARIA tree pattern on the outline (MAS-1728): one tab stop that
// roves with the focus, and the keys over the nodes on screen, whatever their
// level. Every key pressed here checks that exactly one node is a tab stop.
describe('the keyboard in the outline', () => {
  const at = (time) => ({ first_sample_datetime_utc: time })
  const ACQ = [
    batch('b1', '2026-12-02 Bromide', 'd1', at('2026-12-02T10:00:00')),
    batch('b2', '2026-12-09 Uronium', 'd1', at('2026-12-09T10:00:00')),
    batch('b3', '2026-11-20 Nitrate', 'd1', at('2026-11-20T10:00:00'))
  ]

  const items = () => [...document.querySelectorAll('[role="treeitem"]')]
  const stops = () => items().filter((item) => item.getAttribute('tabindex') === '0')
  const stop = () => {
    expect(stops()).toHaveLength(1)
    return labelOf(stops()[0])
  }
  const focused = () => {
    const item = document.activeElement
    expect(item?.getAttribute('role')).toBe('treeitem')
    return labelOf(item)
  }
  const press = async (key, init = {}, target = document.activeElement) => {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })
    target.dispatchEvent(event)
    await flushPromises()
    stop()
    return event
  }
  const walk = async (key, times) => {
    const seen = []
    for (let i = 0; i < times; i++) {
      await press(key)
      seen.push(focused())
    }
    return seen
  }

  it('draws a tree: its items by level, the open ones expanded, where the app is current', async () => {
    await setup()

    const tree = wrapper.find('[role="tree"]')
    expect(tree.exists()).toBe(true)
    expect(items().map((item) => [labelOf(item), item.getAttribute('aria-level')])).toEqual([
      ['Alpha', '1'],
      ['Run 2', '2'],
      ['Run 1', '2'],
      ['Beta', '1']
    ])
    expect(node('Alpha').getAttribute('aria-expanded')).toBe('true')
    expect(node('Beta').getAttribute('aria-expanded')).toBe('false')
    expect(node('Run 1').hasAttribute('aria-expanded')).toBe(false)
    expect(node('Alpha').querySelector(':scope > [role="group"]')).not.toBeNull()
    expect(node('Run 1').getAttribute('aria-current')).toBe('page')
    expect(node('Alpha').getAttribute('aria-current')).toBe('true')
    expect(node('Run 2').hasAttribute('aria-current')).toBe(false)
    // Nothing in a row is a tab stop of its own.
    const tabbable = [...tree.element.querySelectorAll('button, [tabindex="0"]')].filter(
      (element) => element.getAttribute('tabindex') !== '-1'
    )
    expect(tabbable.map(labelOf)).toEqual(['Run 1'])
  })

  it('is one tab stop: the open batch, else the open dataset, else the first node', async () => {
    await setup()
    expect(stop()).toBe('Run 1')

    mocks.app.data.batch.focusedId = null
    await nextTick()
    expect(stop()).toBe('Alpha')

    mocks.app.data.dataset.focusedId = null
    await nextTick()
    expect(stop()).toBe('Alpha')
    expect(node('Alpha').getAttribute('aria-current')).toBeNull()
  })

  it('goes back to the node that had the focus last, while it is on screen', async () => {
    await setup()
    node('Run 2').focus()
    await nextTick()
    expect(stop()).toBe('Run 2')

    node('Run 2').blur()
    await nextTick()
    expect(stop()).toBe('Run 2')

    node('Beta').focus()
    await nextTick()
    expect(stop()).toBe('Beta')

    // Gone from the screen, the open batch takes the tab stop back.
    node('Run 2').focus()
    await nextTick()
    await caret('Alpha').trigger('click')
    expect(stop()).toBe('Alpha')
  })

  it('steps through the nodes on screen with Up, Down, Home and End', async () => {
    await setup()
    node('Alpha').focus()

    expect(await walk('ArrowDown', 4)).toEqual(['Run 2', 'Run 1', 'Beta', 'Beta'])
    expect(await walk('ArrowUp', 4)).toEqual(['Run 1', 'Run 2', 'Alpha', 'Alpha'])
    await press('End')
    expect(focused()).toBe('Beta')
    expect(stop()).toBe('Beta')
    await press('Home')
    expect(focused()).toBe('Alpha')
  })

  it('opens a node with Right, then steps into it; Left steps out, then closes it', async () => {
    answer({ d2: [batch('b3', 'Run 3', 'd2')] })
    await setup()
    node('Beta').focus()

    await press('ArrowRight')
    expect(node('Beta').getAttribute('aria-expanded')).toBe('true')
    expect(focused()).toBe('Beta')
    expect(under('Beta')).toEqual(['Beta', 'Run 3'])

    await press('ArrowRight')
    expect(focused()).toBe('Run 3')
    await press('ArrowRight')
    expect(focused()).toBe('Run 3')

    await press('ArrowLeft')
    expect(focused()).toBe('Beta')
    await press('ArrowLeft')
    expect(node('Beta').getAttribute('aria-expanded')).toBe('false')
    expect(focused()).toBe('Beta')
    await press('ArrowLeft')
    expect(focused()).toBe('Beta')
    // Nothing of the focus changed in the app.
    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.focus).not.toHaveBeenCalled()
  })

  it("brings the focused node's own row into view, not its box with the children", async () => {
    await setup()
    const scrolled = []
    const scrollIntoView = vi.fn(function (options) {
      scrolled.push([this.closest('[role="treeitem"]'), options])
    })
    const original = Element.prototype.scrollIntoView
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      node('Run 1').focus()
      await press('ArrowLeft')
      expect(focused()).toBe('Alpha')
      const [element, options] = scrolled.at(-1)
      expect(element).toBe(node('Alpha'))
      expect(scrollIntoView.mock.contexts.at(-1).classList.contains('node-row')).toBe(true)
      expect(options).toEqual({ block: 'nearest' })
    } finally {
      Element.prototype.scrollIntoView = original
    }
  })

  it('goes to a node with Enter or Space, as a click on its name does', async () => {
    await setup()
    node('Run 2').focus()

    const enter = await press('Enter')
    expect(enter.defaultPrevented).toBe(true)
    expect(mocks.app.data.batch.focus).toHaveBeenCalledWith({ sample_batch_id: 'b2' })
    expect(mocks.app.ui.sidebar.closeFlyout).toHaveBeenCalled()
    expect(current()).toEqual(['Run 2'])

    // A dataset opens, and with a batch of another one open is not focused.
    node('Beta').focus()
    await press(' ')
    expect(node('Beta').getAttribute('aria-expanded')).toBe('true')
    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
    expect(current()).toEqual(['Run 2'])
  })

  it('walks the months of an acquisition workspace as it walks any level', async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ, batchId: 'b1' })
    expect(stop()).toBe('02 - Bromide')
    node('Alpha').focus()

    expect(await walk('ArrowDown', 5)).toEqual([
      'December 2026',
      '09 - Uronium',
      '02 - Bromide',
      'November 2026',
      'Beta'
    ])
    // A batch named by its day under its month is read out by its whole name.
    expect(node('02 - Bromide').getAttribute('aria-label')).toBe('2026-12-02 Bromide')
    expect(node('Alpha').getAttribute('aria-label')).toBe('Alpha')
    expect(node('December 2026').getAttribute('aria-level')).toBe('2')
    expect(node('09 - Uronium').getAttribute('aria-level')).toBe('3')

    node('November 2026').focus()
    await press('ArrowRight')
    expect(node('November 2026').getAttribute('aria-expanded')).toBe('true')
    await press('ArrowRight')
    expect(focused()).toBe('20 - Nitrate')
    await press('ArrowLeft')
    expect(focused()).toBe('November 2026')
    await press('Enter')
    expect(node('November 2026').getAttribute('aria-expanded')).toBe('false')
    await press('ArrowLeft')
    expect(focused()).toBe('Alpha')

    node('09 - Uronium').focus()
    await press('Enter')
    expect(mocks.app.data.batch.focus).toHaveBeenCalledWith({ sample_batch_id: 'b2' })
  })

  it("takes a dataset's + from the key, and on a batch nothing", async () => {
    await setup({ batchId: null })
    node('Run 2').focus()
    await press('+')
    expect(mocks.batchMenu.dialog.op).toBeNull()

    node('Beta').focus()
    const plus = await press('+', { shiftKey: true })
    expect(plus.defaultPrevented).toBe(true)
    expect(mocks.app.data.dataset.focus).toHaveBeenCalledWith({ dataset_id: 'd2' })
    expect(mocks.batchMenu.dialog.op).toBe('create')
  })

  it("opens the focused node's menu on the menu key, under its row", async () => {
    await setup()
    const keyMenu = (item) =>
      item.dispatchEvent(
        new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 5, clientY: 900 })
      )
    const row = (label) => node(label).querySelector(':scope > .node-row')
    row('Alpha').getBoundingClientRect = () => ({ left: 10, bottom: 40 })

    node('Alpha').focus()
    keyMenu(node('Alpha'))
    expect(mocks.datasetMenu.onClick).toHaveBeenCalledTimes(1)
    const [{ data, originalEvent }] = mocks.datasetMenu.onClick.mock.calls[0]
    expect(data.dataset_id).toBe('d1')
    expect([originalEvent.clientX, originalEvent.clientY]).toEqual([34, 40])

    keyMenu(node('Run 2'))
    expect(mocks.batchMenu.onClick.mock.calls[0][0].data.sample_batch_id).toBe('b2')
    expect(mocks.datasetMenu.onClick).toHaveBeenCalledTimes(1)
  })

  // A right-click in an open node but off its own row, on a note under it,
  // goes on up to the outline's empty-space menu, as before the tree.
  it('leaves a right-click on a note under a node to the outline', async () => {
    mocks.get = vi.fn(() => new Promise(() => {}))
    await setup()
    await caret('Beta').trigger('click')
    const note = [...node('Beta').querySelectorAll('.outline-note')].find((li) =>
      li.textContent.includes('Loading batches')
    )

    note.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))

    expect(mocks.datasetMenu.onClick).toHaveBeenCalledTimes(1)
    expect(mocks.datasetMenu.onClick.mock.calls[0][0].data).toBeNull()
  })

  it('leaves a key on a control in a row, or with a modifier, alone', async () => {
    await setup({ batchId: null })
    node('Alpha').focus()
    const plus = wrapper.find('button[aria-label="Create batch in Alpha"]').element
    expect(plus.getAttribute('tabindex')).toBe('-1')

    const onButton = await press('ArrowDown', {}, plus)
    expect(onButton.defaultPrevented).toBe(false)
    expect(focused()).toBe('Alpha')

    const withCtrl = await press('ArrowDown', { ctrlKey: true })
    expect(withCtrl.defaultPrevented).toBe(false)
    expect(focused()).toBe('Alpha')

    const other = await press('a')
    expect(other.defaultPrevented).toBe(false)
  })

  // The keys stop the list's scroll where they find nowhere to go too.
  it('takes its own keys even at the ends', async () => {
    await setup()
    node('Beta').focus()
    expect((await press('ArrowDown')).defaultPrevented).toBe(true)
    expect(focused()).toBe('Beta')
  })
})
