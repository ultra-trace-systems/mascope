import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount, flushPromises } from '@vue/test-utils'

// The outline's count of new samples on a batch built from a filter: one
// request per dataset shown open, a filled badge where there is something new,
// and the count asked again once such a batch changed. The real outline store
// over stubs of the data stores, as in SidebarOutline.spec.js.

const mocks = vi.hoisted(() => ({ app: null, get: null, handlers: new Map(), onLogin: [] }))

vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/stores/auth', () => ({
  useAuth: () => ({ onLogin: (callback) => mocks.onLogin.push(callback) })
}))
vi.mock('@/api', () => ({
  api: {
    http: { get: (...args) => mocks.get(...args) },
    socket: {
      on: (event, handler) => mocks.handlers.set(event, handler),
      off: (event) => mocks.handlers.delete(event),
      addSubscription: vi.fn(),
      removeSubscription: vi.fn()
    }
  }
}))
vi.mock('@/lib/base', async () => ({
  BaseCountBadge: (await import('@/lib/base/BaseCountBadge.vue')).default,
  BaseStatusIcon: { props: ['status'], template: '<span class="status" />' }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useDatasetContextMenu: () => ({ onClick: vi.fn(), dialog: {} }),
  useBatchContextMenu: () => ({ onClick: vi.fn(), dialog: {} }),
  useBatchStatus: () => ({ config: {} })
}))

import SidebarOutline from '@/lib/sidebar/SidebarOutline.vue'

const COUNTS = '/sample/batches/refresh/counts'
const RECIPE = { filter: { v: 1 }, excluded: [] }

const store = (key, list, focusedId) =>
  reactive({
    list,
    pending: false,
    focusedId,
    get focused() {
      return this.list.find((record) => record[key] === this.focusedId) ?? null
    },
    focus: vi.fn()
  })
const batch = (id, datasetId, source_filter = null) => ({
  sample_batch_id: id,
  sample_batch_name: `Run ${id}`,
  dataset_id: datasetId,
  status: 'ready',
  source_filter
})

let pinia
let wrapper
// What the server answers: the batches and the new-sample counts by dataset.
let batchesOf
let newOf

const setup = async (batches) => {
  mocks.app = reactive({
    data: {
      workspace: {
        focused: { workspace_id: 'w1', is_system: false },
        focusedId: 'w1'
      },
      dataset: store(
        'dataset_id',
        [
          { dataset_id: 'd1', dataset_name: 'Alpha' },
          { dataset_id: 'd2', dataset_name: 'Beta' }
        ],
        'd1'
      ),
      batch: store('sample_batch_id', batches, null)
    },
    ui: { destination: { home: vi.fn() }, sidebar: { closeFlyout: vi.fn() } }
  })
  wrapper = mount(SidebarOutline, {
    global: {
      directives: {
        tooltip: (el, { value }) => (el.dataset.tip = value?.value ?? value ?? '')
      },
      stubs: { Button: true }
    }
  })
  await flushPromises()
}

const node = (name) =>
  wrapper.findAll('[role="treeitem"]').find((item) => item.attributes('aria-label') === name)
const badge = (id) => node(`Run ${id}`).find('.count-badge')
const toggle = async (name) => {
  await node(name).find('.caret').trigger('click')
  await flushPromises()
}
const asked = () =>
  mocks.get.mock.calls.filter(([url]) => url === COUNTS).map(([, { params }]) => params.dataset_id)
const updated = async (record, changed_fields = undefined) => {
  mocks.handlers.get('batch_updated')({
    record_id: record.sample_batch_id,
    record,
    changed_fields
  })
  await flushPromises()
}
const created = async (record) => {
  mocks.handlers.get('batch_created')({ record_id: record.sample_batch_id, record })
  await flushPromises()
}
const signIn = async () => {
  mocks.onLogin.forEach((callback) => callback())
  await flushPromises()
}

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  mocks.handlers.clear()
  mocks.onLogin = []
  batchesOf = {}
  newOf = {}
  mocks.get = vi.fn(async (url, { params }) =>
    url === COUNTS
      ? Object.entries(newOf[params.dataset_id] ?? {}).map(([sample_batch_id, n]) => ({
          sample_batch_id,
          new: n
        }))
      : (batchesOf[params.dataset_id] ?? [])
  )
})

afterEach(() => {
  wrapper?.unmount()
  disposePinia(pinia)
})

describe('the new samples of a batch built from a filter', () => {
  it('are counted once, and say so in a filled badge beside the status', async () => {
    newOf = { d1: { b1: 3, b2: 1, b3: 0 } }
    await setup([
      batch('b1', 'd1', RECIPE),
      batch('b2', 'd1', RECIPE),
      batch('b3', 'd1', RECIPE),
      batch('b4', 'd1')
    ])

    expect(asked()).toEqual(['d1'])
    expect(mocks.get).toHaveBeenCalledWith(COUNTS, {
      params: { dataset_id: 'd1' },
      use: 'read',
      type: 'count_new_samples',
      errors: 'inline'
    })
    expect(badge('b1').text()).toBe('3')
    expect(badge('b1').classes()).toContain('fresh')
    expect(badge('b1').attributes('aria-label')).toBe("3 new samples match the batch's filter")
    expect(badge('b1').element.dataset.tip).toBe("3 new samples match the batch's filter")
    expect(badge('b1').element.nextElementSibling.className).toBe('status')
    expect(badge('b2').attributes('aria-label')).toBe("1 new sample matches the batch's filter")
    // Nothing new, and no filter: no badge
    expect(badge('b3').exists()).toBe(false)
    expect(badge('b4').exists()).toBe(false)
  })

  // The status alone gives way to a long name; a badge would be missed.
  it('stay in sight beside a long name, where the status alone gives way', async () => {
    newOf = { d1: { b1: 3, b2: 0 } }
    await setup([batch('b1', 'd1', RECIPE), batch('b2', 'd1', RECIPE)])

    expect(node('Run b1').find('.end-yields').exists()).toBe(false)
    expect(node('Run b2').find('.end-yields').exists()).toBe(true)
  })

  it('are not asked for where no batch was built from a filter', async () => {
    await setup([batch('b1', 'd1')])

    expect(asked()).toEqual([])
  })

  it('are asked for when another dataset is opened, and when it is opened again', async () => {
    batchesOf = { d2: [batch('b5', 'd2', RECIPE)] }
    newOf = { d2: { b5: 2 } }
    await setup([batch('b1', 'd1')])

    await toggle('Beta')
    expect(asked()).toEqual(['d2'])
    expect(badge('b5').text()).toBe('2')

    await toggle('Beta')
    newOf = { d2: { b5: 6 } }
    await toggle('Beta')
    expect(asked()).toEqual(['d2', 'd2'])
    expect(badge('b5').text()).toBe('6')
  })

  it('are not asked for again in the datasets already open', async () => {
    batchesOf = { d2: [batch('b5', 'd2', RECIPE)] }
    await setup([batch('b1', 'd1', RECIPE)])

    await toggle('Beta')

    expect(asked()).toEqual(['d1', 'd2'])
  })

  // A refresh applied sends the batch's whole record.
  it('are asked for again once a refresh is applied', async () => {
    newOf = { d1: { b1: 3 } }
    await setup([batch('b1', 'd1', RECIPE)])

    newOf = { d1: { b1: 0 } }
    await updated(batch('b1', 'd1', { ...RECIPE, refreshed_utc: '2027-01-02T10:00:00Z' }))

    expect(asked()).toEqual(['d1', 'd1'])
    expect(badge('b1').exists()).toBe(false)
  })

  it('are asked for once for several batches changed together', async () => {
    await setup([batch('b1', 'd1', RECIPE), batch('b2', 'd1', RECIPE)])

    updated(batch('b1', 'd1', RECIPE))
    await updated(batch('b2', 'd1', RECIPE))

    expect(asked()).toEqual(['d1', 'd1'])
  })

  it('are not asked for on a change of status, of a batch with no filter, or out of sight', async () => {
    await setup([batch('b1', 'd1', RECIPE), batch('b2', 'd1')])

    await updated(batch('b1', 'd1', RECIPE), ['status'])
    await updated(batch('b2', 'd1'))
    await updated(batch('b9', 'd9', RECIPE))

    expect(asked()).toEqual(['d1'])
  })

  // A move ends with the batch's arrival: no update follows it.
  it('are asked for when a batch is moved into a dataset already counted', async () => {
    batchesOf = { d2: [batch('b5', 'd2', RECIPE)] }
    await setup([batch('b1', 'd1', RECIPE)])
    await toggle('Beta')

    newOf = { d2: { b6: 5 } }
    await created(batch('b6', 'd2', RECIPE))

    expect(asked()).toEqual(['d1', 'd2', 'd2'])
    expect(badge('b6').text()).toBe('5')
  })

  it('are not asked for when a batch with no filter arrives, or one out of sight', async () => {
    await setup([batch('b1', 'd1', RECIPE)])

    await created(batch('b2', 'd1'))
    await created(batch('b9', 'd9', RECIPE))

    expect(asked()).toEqual(['d1'])
  })

  // Signing out reloads nothing, and the count depends on who asks.
  it('are forgotten and asked for again when another person signs in', async () => {
    newOf = { d1: { b1: 12 } }
    await setup([batch('b1', 'd1', RECIPE)])
    const answers = []
    mocks.get = vi.fn(() => new Promise((resolve) => answers.push(resolve)))

    await signIn()

    expect(asked()).toEqual(['d1'])
    expect(badge('b1').exists()).toBe(false)
    answers[0]([{ sample_batch_id: 'b1', new: 2 }])
    await flushPromises()
    expect(badge('b1').text()).toBe('2')
  })

  it('do not take an answer the last person was still waiting for', async () => {
    await setup([batch('b1', 'd1', RECIPE)])
    let answer
    mocks.get = vi.fn(() => new Promise((resolve) => (answer = resolve)))
    await updated(batch('b1', 'd1', RECIPE))
    const late = answer
    // The dataset is closed by the time the next person signs in: nothing is
    // asked for it, and the late answer must still not be kept.
    await toggle('Alpha')

    await signIn()
    late([{ sample_batch_id: 'b1', new: 12 }])
    await flushPromises()
    mocks.get = vi.fn(() => new Promise(() => {}))
    await toggle('Alpha')

    expect(badge('b1').exists()).toBe(false)
  })

  it('are asked for once a batch made by hand is given a filter', async () => {
    newOf = { d1: { b1: 4 } }
    await setup([batch('b1', 'd1')])

    mocks.app.data.batch.list = [batch('b1', 'd1', RECIPE)]
    await flushPromises()

    expect(asked()).toEqual(['d1'])
    expect(badge('b1').text()).toBe('4')
  })

  it('show no badge when the count fails', async () => {
    newOf = { d1: { b1: 3 } }
    await setup([batch('b1', 'd1', RECIPE)])
    mocks.get = vi.fn().mockRejectedValue(new Error('down'))

    await updated(batch('b1', 'd1', RECIPE))

    expect(asked()).toEqual(['d1'])
    expect(badge('b1').exists()).toBe(false)
  })

  // Two counts at once answer in either order: the one asked last is the one.
  it('keep the newer of two counts when the older answers last', async () => {
    await setup([batch('b1', 'd1', RECIPE)])
    const answers = []
    mocks.get = vi.fn(() => new Promise((resolve) => answers.push(resolve)))
    await updated(batch('b1', 'd1', RECIPE))
    await updated(batch('b1', 'd1', RECIPE))

    answers[1]([{ sample_batch_id: 'b1', new: 0 }])
    answers[0]([{ sample_batch_id: 'b1', new: 5 }])
    await flushPromises()

    expect(badge('b1').exists()).toBe(false)
  })

  it('are forgotten with the workspace', async () => {
    newOf = { d1: { b1: 3 } }
    await setup([batch('b1', 'd1', RECIPE)])
    mocks.get = vi.fn(() => new Promise(() => {}))

    mocks.app.data.workspace.focusedId = 'w2'
    await nextTick()
    await toggle('Alpha')

    expect(asked()).toEqual(['d1'])
    expect(badge('b1').exists()).toBe(false)
  })
})
