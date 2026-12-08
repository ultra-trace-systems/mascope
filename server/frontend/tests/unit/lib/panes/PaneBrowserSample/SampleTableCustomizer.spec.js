import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'

// The listing's MS2 group count is a column the customizer offers, named
// "MS2 groups", and one the default columns leave hidden.

const mocks = vi.hoisted(() => ({ app: null, customizer: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/runtime', () => ({
  runtime: {
    meta: {},
    config: {
      sample_table_defaults: {
        columns: ['sample_item_name', 'index'],
        sort_field: 'index',
        sort_order: -1
      }
    }
  }
}))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useCustomizerPopover: () => mocks.customizer
}))

import SampleTableCustomizer from '@/lib/panes/PaneBrowserSample/SampleTableCustomizer.vue'

const SAMPLES = [
  { index: 1, sample_item_name: 'Blank', ms2_group_count: 0, sample_item_attributes: {} },
  { index: 2, sample_item_name: 'Run', ms2_group_count: 3, sample_item_attributes: {} }
]

beforeEach(() => {
  localStorage.clear()
  mocks.app = reactive({ data: { sample: { list: [] } } })
  mocks.customizer = reactive({ config: {}, popover: null, show: vi.fn() })
})

const ListboxStub = { name: 'ListboxStub', props: ['options'], template: '<div />' }

async function mountCustomizer() {
  const wrapper = mount(SampleTableCustomizer, {
    global: {
      directives: { tooltip: {} },
      stubs: {
        Button: true,
        Popover: { template: '<div><slot /></div>' },
        SelectButton: true,
        Listbox: ListboxStub
      }
    }
  })
  mocks.app.data.sample.list = SAMPLES
  await nextTick()
  return wrapper
}

describe('the MS2 column in the customizer', () => {
  it('is offered as "MS2 groups", a number', async () => {
    const wrapper = await mountCustomizer()
    const options = wrapper.findComponent(ListboxStub).props('options')
    expect(options.find(({ field }) => field === 'ms2_group_count')).toEqual({
      field: 'ms2_group_count',
      kind: 'standard',
      label: 'MS2 groups',
      type: 'number'
    })
  })

  it('is hidden by default', async () => {
    await mountCustomizer()
    expect(mocks.customizer.config.columns.map(({ field }) => field)).toEqual([
      'sample_item_name',
      'index'
    ])
  })
})
