import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { mount } from '@vue/test-utils'

// With no batch open, the main area says the next step down the chain: the
// workspaces to open, the first dataset or batch to create, or the outline to
// pick a batch in. Nothing while the chain loads.

const mocks = vi.hoisted(() => ({ app: null, datasetMenu: null, batchMenu: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
// The workspace module's icons, without the API client it loads for its store.
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useDatasetContextMenu: () => mocks.datasetMenu,
  useBatchContextMenu: () => mocks.batchMenu
}))
vi.mock('@/lib/base', async () => ({
  BaseEmptyState: (await import('@/lib/base/BaseEmptyState.vue')).default
}))

import MainAreaEmpty from '@/lib/sidebar/MainAreaEmpty.vue'

const WORKSPACES = [
  { workspace_id: 'w1', workspace_name: 'Lab', is_system: false },
  { workspace_id: 'w2', workspace_name: 'Acquisitions X', is_system: true }
]

let wrapper

const setup = ({ workspace = null, datasets = [], dataset = null, batches = [] } = {}) => {
  mocks.app = reactive({
    data: {
      workspace: { list: WORKSPACES, focused: workspace, pending: false },
      dataset: { list: datasets, focused: dataset, pending: false },
      batch: { list: batches, pending: false }
    }
  })
  wrapper = mount(MainAreaEmpty, {
    global: {
      stubs: {
        Button: {
          props: ['label'],
          emits: ['click'],
          template: '<button @click="$emit(\'click\')">{{ label }}</button>'
        }
      }
    }
  })
}

beforeEach(() => {
  mocks.datasetMenu = { dialog: { op: null } }
  mocks.batchMenu = { dialog: { op: null } }
})
afterEach(() => wrapper?.unmount())

describe('the main area with no batch open', () => {
  it('lists the workspaces to open, with no workspace open', async () => {
    setup()

    expect(wrapper.text()).toContain('Choose a workspace')
    const choices = wrapper.findAll('.workspace-choice')
    expect(choices.map((choice) => choice.text())).toEqual(['Lab', 'Acquisitions X'])

    await choices[1].trigger('click')
    expect(mocks.app.data.workspace.focused).toEqual(WORKSPACES[1])
  })

  it('offers the first dataset in an empty workspace', async () => {
    setup({ workspace: WORKSPACES[0] })

    expect(wrapper.text()).toContain('No datasets yet')
    await wrapper.find('button').trigger('click')
    expect(mocks.datasetMenu.dialog.op).toBe('create')
  })

  it('offers the first batch in an empty dataset', async () => {
    const dataset = { dataset_id: 'd1' }
    setup({ workspace: WORKSPACES[0], datasets: [dataset], dataset })

    expect(wrapper.text()).toContain('No batches yet')
    await wrapper.find('button').trigger('click')
    expect(mocks.batchMenu.dialog.op).toBe('create')
  })

  it('points at the outline otherwise', () => {
    const dataset = { dataset_id: 'd1' }
    setup({
      workspace: WORKSPACES[0],
      datasets: [dataset],
      dataset,
      batches: [{ sample_batch_id: 'b1' }]
    })

    expect(wrapper.text()).toContain('No batch open')
    expect(wrapper.text()).toContain("Pick a batch in the sidebar's outline")
  })

  it('says nothing while the chain loads', async () => {
    setup({ workspace: WORKSPACES[0] })
    mocks.app.data.dataset.pending = true
    await nextTick()

    expect(wrapper.text()).toBe('')
  })
})
