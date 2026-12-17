import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'

// The sidebar's outline over the selection stores: it marks the focused chain
// from their state, focuses what is clicked, and keeps the open batch on
// screen while another dataset is only opened (docs/dev/ux_review_2026_10.md,
// decision D1). The real outline store; the data stores are stubs that record
// what they are asked.

const mocks = vi.hoisted(() => ({ app: null, get: null, datasetMenu: null, batchMenu: null }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/api', () => ({ api: { http: { get: (...args) => mocks.get(...args) } } }))
// The Base barrel reaches the app's runtime config; the outline draws two of
// its components.
vi.mock('@/lib/base', async () => ({
  BaseCountBadge: (await import('@/lib/base/BaseCountBadge.vue')).default,
  BaseStatusIcon: {
    props: ['status', 'config', 'onAction'],
    template: '<span class="status" :data-status="status" @click="onAction()" />'
  }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useDatasetContextMenu: () => mocks.datasetMenu,
  useBatchContextMenu: () => mocks.batchMenu,
  useBatchStatus: () => ({ config: {} })
}))

import SidebarOutline from '@/lib/sidebar/SidebarOutline.vue'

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
      directives: { tooltip: {} },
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

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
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
  // dataset left; the outline lists each dataset's own batches meanwhile.
  it('keeps each dataset its own batches while the picked one loads', async () => {
    mocks.get = vi.fn().mockResolvedValue([batch('b3', 'Run 3', 'd2')])
    await setup()
    await nameButton('Beta').trigger('click')
    await flushPromises()

    await nameButton('Run 3').trigger('click')
    mocks.app.data.batch.pending = true
    await nextTick()

    const under = (label) =>
      [...node(label).querySelectorAll('button.name')].map((b) => b.textContent)
    expect(mocks.app.data.dataset.focusedId).toBe('d2')
    expect(under('Beta')).toEqual(['Beta', 'Run 3'])
    expect(under('Alpha')).toEqual(['Alpha', 'Run 2', 'Run 1'])

    // The store's load lands: the dataset left keeps the batches it had.
    mocks.app.data.batch.list = [batch('b3', 'Run 3', 'd2')]
    mocks.app.data.batch.pending = false
    await nextTick()
    expect(under('Beta')).toEqual(['Beta', 'Run 3'])
    expect(under('Alpha')).toEqual(['Alpha', 'Run 2', 'Run 1'])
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
  const ACQ_BATCHES = [
    batch('b1', '2026-12-02', 'd1', { first_sample_datetime_utc: '2026-12-02T10:00:00' }),
    batch('b2', '2026-12-09', 'd1', { first_sample_datetime_utc: '2026-12-09T10:00:00' }),
    batch('b3', '2026-11-20', 'd1', { first_sample_datetime_utc: '2026-11-20T10:00:00' })
  ]

  it('groups the batches by month, closed but for the focused batch', async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ_BATCHES, batchId: 'b1' })

    expect(caret('December 2026').attributes('aria-expanded')).toBe('true')
    expect(caret('November 2026').attributes('aria-expanded')).toBe('false')
    expect(nameButton('2026-12-09')).toBeTruthy()
    expect(nameButton('2026-11-20')).toBeUndefined()
    expect(current()).toEqual(['2026-12-02'])
  })

  it('opens a month from its name or its caret', async () => {
    await setup({ workspace: ACQ_WS, batches: ACQ_BATCHES, batchId: 'b1' })

    await nameButton('November 2026').trigger('click')
    expect(nameButton('2026-11-20')).toBeTruthy()

    await caret('November 2026').trigger('click')
    expect(nameButton('2026-11-20')).toBeUndefined()
  })

  // A workspace a person named like one is theirs, not an instrument's.
  it('keeps a user workspace a flat list of batches', async () => {
    await setup({
      workspace: { workspace_id: 'w3', workspace_name: 'Acquisitions copy', is_system: false },
      batches: ACQ_BATCHES,
      batchId: 'b1'
    })

    expect(wrapper.text()).not.toContain('December 2026')
    expect(nameButton('2026-11-20')).toBeTruthy()
  })
})
