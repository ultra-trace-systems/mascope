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
const SelectButtonStub = {
  name: 'SelectButtonStub',
  props: ['modelValue', 'options'],
  emits: ['update:modelValue'],
  template: '<div />'
}

async function mountCustomizer(samples = SAMPLES) {
  const wrapper = mount(SampleTableCustomizer, {
    global: {
      directives: { tooltip: {} },
      stubs: {
        Button: true,
        Popover: { template: '<div><slot /></div>' },
        SelectButton: SelectButtonStub,
        Listbox: ListboxStub
      }
    }
  })
  mocks.app.data.sample.list = samples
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

// A record as the sample view gives it: the fields a user reads beside the
// database keys, and a custom attribute whose name happens to end in _id.
const RECORD = {
  index: 1,
  sample_item_id: 'si-1',
  sample_file_id: 'sf-1',
  instrument_function_id: 'if-1',
  sample_batch_id: 'sb-1',
  ionization_mode_id: 'im-1',
  filter_id: 'f-1',
  acquisition_id: 'a-1',
  step_id: 's-1',
  sequence_run_id: 'sr-1',
  agent_id: 'ag-1',
  method_binding_id: 'mb-1',
  sample_item_name: 'Run',
  polarity: '+',
  sample_item_attributes: { lims_id: 'L-7' }
}
const ID_FIELDS = Object.keys(RECORD).filter((field) => field.endsWith('_id'))

describe('internal id columns in the customizer', () => {
  const listed = (wrapper) =>
    wrapper
      .findComponent(ListboxStub)
      .props('options')
      .map(({ field }) => field)

  async function openTab(wrapper, tab) {
    wrapper.findComponent(SelectButtonStub).vm.$emit('update:modelValue', tab)
    await nextTick()
  }

  it('offers a tab of their own, Advanced', async () => {
    const wrapper = await mountCustomizer([RECORD])
    expect(wrapper.findComponent(SelectButtonStub).props('options')).toEqual([
      'All',
      'Selected',
      'Advanced'
    ])
  })

  it('leaves every *_id field of the record out of All', async () => {
    const wrapper = await mountCustomizer([RECORD])
    const all = listed(wrapper)
    expect(all.filter((field) => ID_FIELDS.includes(field))).toEqual([])
    // ... but not the user's own attribute, nor the fields a user reads.
    expect(all).toEqual(expect.arrayContaining(['sample_item_name', 'polarity', 'lims_id']))
  })

  it('lists them all under Advanced, filter_id still labelled Filter', async () => {
    const wrapper = await mountCustomizer([RECORD])
    await openTab(wrapper, 'Advanced')
    expect(listed(wrapper).sort()).toEqual([...ID_FIELDS].sort())
    const options = wrapper.findComponent(ListboxStub).props('options')
    expect(options.find(({ field }) => field === 'filter_id').label).toBe('Filter')
  })

  // A configuration stored before the columns moved to Advanced keeps showing
  // the one it names, and lists it under Selected.
  it('keeps a stored configuration that names one', async () => {
    const stored = {
      columns: [
        { field: 'sample_item_name', kind: 'standard', label: 'Sample', type: 'string' },
        { field: 'sample_file_id', kind: 'standard', label: 'Sample file id', type: 'string' }
      ],
      sortField: 'index',
      sortOrder: -1
    }
    localStorage.setItem('mascope.browser.sample.tableConfig', JSON.stringify(stored))
    const wrapper = await mountCustomizer([RECORD])
    expect(mocks.customizer.config.columns.map(({ field }) => field)).toEqual([
      'sample_item_name',
      'sample_file_id'
    ])
    await openTab(wrapper, 'Selected')
    expect(listed(wrapper)).toEqual(['sample_file_id', 'sample_item_name'])
  })
})
