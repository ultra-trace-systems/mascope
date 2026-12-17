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

// The name button of the node with this label, and the node itself.
const nameButton = (label) =>
  wrapper.findAll('button.name').find((button) => button.text() === label)
const node = (label) => nameButton(label)?.element.closest('li')
const caret = (label) => wrapper.find(`button[aria-label$="${label}"].caret`)
const current = () => wrapper.findAll('[aria-current="page"]').map((button) => button.text())
const under = (label) => [...node(label).querySelectorAll('button.name')].map((b) => b.textContent)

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

    expect(wrapper.findAll('button.name').map((button) => button.text())).toEqual([
      'Alpha',
      'Run 2',
      'Run 1',
      'Beta'
    ])
    expect(caret('Alpha').attributes('aria-expanded')).toBe('true')
    expect(caret('Beta').attributes('aria-expanded')).toBe('false')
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
    expect(nameButton('Run 3')).toBeTruthy()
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
    nameButton('Run 2').element.addEventListener('mouseleave', left)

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

    await nameButton('Run 2').trigger('click')

    expect(mocks.app.data.batch.focus).toHaveBeenCalledWith({ sample_batch_id: 'b2' })
    expect(mocks.app.ui.destination.home).toHaveBeenCalled()
    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
  })

  // The open batch's ledger stays on screen until a batch is picked: the
  // dataset is opened, and its batches read for the outline alone.
  it('on another dataset opens it and leaves the open batch focused', async () => {
    mocks.get = vi.fn().mockResolvedValue([batch('b3', 'Run 3', 'd2')])
    await setup()

    await nameButton('Beta').trigger('click')
    await flushPromises()

    expect(mocks.app.data.dataset.focus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.unfocus).not.toHaveBeenCalled()
    expect(mocks.app.data.batch.focusedId).toBe('b1')
    expect(mocks.get).toHaveBeenCalledWith('/sample/batches', {
      params: { dataset_id: 'd2' },
      use: 'read',
      type: 'load_batches'
    })
    expect(caret('Beta').attributes('aria-expanded')).toBe('true')
    expect(nameButton('Run 3')).toBeTruthy()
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
    await nameButton('Beta').trigger('click')
    await flushPromises()

    await nameButton('Run 3').trigger('click')

    expect(mocks.app.data.batch.lazyFocus).toHaveBeenCalledWith({ sample_batch_id: 'b3' })
    expect(mocks.app.data.dataset.focus).toHaveBeenCalledWith({ dataset_id: 'd2' })
    expect(mocks.app.data.batch.focus).not.toHaveBeenCalled()
    expect(mocks.app.ui.sidebar.closeFlyout).toHaveBeenCalled()
  })

  it('on a dataset with no batch open focuses it', async () => {
    await setup({ batchId: null })

    await nameButton('Beta').trigger('click')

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
    await nameButton('Beta').trigger('click')
    await flushPromises()

    await nameButton('Run 3').trigger('click')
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
    expect(nameButton('Run 1')).toBeTruthy()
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

    expect(nameButton('Run 4')).toBeTruthy()
    expect(nameButton('Run 3')).toBeUndefined()
  })

  it('starts closed in another workspace, but for what it focuses', async () => {
    await setup()
    await caret('Beta').trigger('click')
    expect(caret('Beta').attributes('aria-expanded')).toBe('true')

    mocks.app.data.workspace.focusedId = 'w9'
    await nextTick()

    expect(caret('Beta').attributes('aria-expanded')).toBe('false')
  })

  it('on a caret opens or closes the node and focuses nothing', async () => {
    await setup()

    await caret('Alpha').trigger('click')
    expect(caret('Alpha').attributes('aria-expanded')).toBe('false')
    expect(nameButton('Run 1')).toBeUndefined()

    await caret('Alpha').trigger('click')
    expect(caret('Alpha').attributes('aria-expanded')).toBe('true')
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
    await nameButton('Beta').trigger('click')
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
    expect(nameButton('Run 4')).toBeTruthy()

    await fire('deleted', 'b3')
    expect(under('Beta')).toEqual(['Beta', 'Run 4'])

    await fire('created', 'b5', batch('b5', 'Run 5', 'd2'))
    await fire('created', 'b6', batch('b6', 'Run 6', 'd9'))
    expect(under('Beta')).toEqual(['Beta', 'Run 5', 'Run 4'])
    expect(nameButton('Run 6')).toBeUndefined()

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

    await nameButton('Run 3').trigger('click')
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

    await nameButton('Beta').trigger('click')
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

    expect(caret('December 2026').attributes('aria-expanded')).toBe('true')
    expect(caret('November 2026').attributes('aria-expanded')).toBe('false')
    expect(nameButton('09 - Uronium')).toBeTruthy()
    expect(nameButton('20 - Nitrate')).toBeUndefined()
    expect(current()).toEqual(['02 - Bromide'])
  })

  it('opens a month from its name or its caret', async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ_BATCHES, batchId: 'b1' })

    await nameButton('November 2026').trigger('click')
    expect(nameButton('20 - Nitrate')).toBeTruthy()

    await caret('November 2026').trigger('click')
    expect(nameButton('20 - Nitrate')).toBeUndefined()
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
    expect(nameButton('02 - Bromide').attributes('data-tip')).toBe('2026-12-02 Bromide')
    expect(nameButton('Blank run').attributes('data-tip')).toBe('Blank run')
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
    expect(nameButton('2026-11-20 Nitrate')).toBeTruthy()
  })
})
