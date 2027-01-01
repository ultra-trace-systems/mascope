import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import PrimeVue from 'primevue/config'
import Listbox from 'primevue/listbox'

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

// The sample strip (MAS-713) draws the table only once it is opened, after the
// batch's samples came in: the columns are read on mount then, not only when
// the list changes.
describe('the customizer drawn after the samples loaded', () => {
  it('reads the columns as it mounts', async () => {
    mocks.app.data.sample.list = SAMPLES
    mount(SampleTableCustomizer, {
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
    await nextTick()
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

// PrimeVue's Listbox hands back only the options it lists on a keyboard
// selection: Ctrl+A every listed option, a Shift range a slice of them. The
// list shows the open tab's columns narrowed by its search box, so a shown
// column it does not list must survive either (mascope#3994). These mount the
// real Listbox, as the stub never reaches its keyboard paths.
describe('the column list with the real Listbox', () => {
  const shown = () => mocks.customizer.config.columns.map(({ field }) => field)

  async function mountReal() {
    const wrapper = mount(SampleTableCustomizer, {
      attachTo: document.body,
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: {} },
        stubs: {
          Button: true,
          Popover: { template: '<div><slot /></div>' },
          SelectButton: SelectButtonStub
        }
      }
    })
    mocks.app.data.sample.list = [RECORD]
    await nextTick()
    return wrapper
  }

  async function openTab(wrapper, tab) {
    wrapper.findComponent(SelectButtonStub).vm.$emit('update:modelValue', tab)
    await nextTick()
  }

  const list = (wrapper) => wrapper.findComponent(Listbox).find('[role="listbox"]')

  async function ctrlA(wrapper) {
    await list(wrapper).trigger('keydown', { code: 'KeyA', key: 'a', ctrlKey: true })
  }

  // Focus the list, hold Shift on its focused option, and extend the range
  // down by one.
  async function shiftRange(wrapper) {
    const el = list(wrapper)
    await el.trigger('focus')
    await el.trigger('keydown', { code: 'ShiftLeft', key: 'Shift', shiftKey: true })
    await el.trigger('keydown', { code: 'ArrowDown', key: 'ArrowDown', shiftKey: true })
  }

  async function clickOption(wrapper, label) {
    const option = wrapper
      .findComponent(Listbox)
      .findAll('[role="option"]')
      .find((o) => o.text() === label)
    await option.trigger('click')
  }

  async function search(wrapper, text) {
    await wrapper.findComponent(Listbox).find('input').setValue(text)
  }

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('keeps Sample and # on Ctrl+A under Advanced', async () => {
    const wrapper = await mountReal()
    expect(shown()).toEqual(['sample_item_name', 'index'])
    await openTab(wrapper, 'Advanced')
    await ctrlA(wrapper)
    expect(shown().slice(0, 2)).toEqual(['sample_item_name', 'index'])
    expect(shown().slice(2).sort()).toEqual([...ID_FIELDS].sort())
  })

  it('keeps Polarity on Ctrl+A under Advanced', async () => {
    const wrapper = await mountReal()
    await clickOption(wrapper, 'Polarity')
    expect(shown()).toEqual(['sample_item_name', 'index', 'polarity'])
    await openTab(wrapper, 'Advanced')
    await ctrlA(wrapper)
    expect(shown().slice(0, 3)).toEqual(['sample_item_name', 'index', 'polarity'])
  })

  it('keeps a column added from Advanced on Ctrl+A under All', async () => {
    const wrapper = await mountReal()
    await openTab(wrapper, 'Advanced')
    await clickOption(wrapper, 'Sample file id')
    expect(shown()).toContain('sample_file_id')
    await openTab(wrapper, 'All')
    await ctrlA(wrapper)
    expect(shown()).toContain('sample_file_id')
    expect(shown().filter((field) => ID_FIELDS.includes(field))).toEqual(['sample_file_id'])
  })

  it('drops nothing outside the list on a Shift range under Advanced', async () => {
    const wrapper = await mountReal()
    await openTab(wrapper, 'Advanced')
    await shiftRange(wrapper)
    expect(shown().slice(0, 2)).toEqual(['sample_item_name', 'index'])
    expect(shown().length).toBe(4)
  })

  it('drops nothing outside the list on a Shift range under All', async () => {
    const wrapper = await mountReal()
    await openTab(wrapper, 'Advanced')
    await clickOption(wrapper, 'Sample file id')
    await openTab(wrapper, 'All')
    await shiftRange(wrapper)
    expect(shown()).toContain('sample_file_id')
  })

  it('keeps the shown columns a search hides on Ctrl+A', async () => {
    const wrapper = await mountReal()
    await search(wrapper, 'pol')
    await ctrlA(wrapper)
    expect(shown()).toEqual(['sample_item_name', 'index', 'polarity'])
  })

  it('still toggles one column on a click', async () => {
    const wrapper = await mountReal()
    await clickOption(wrapper, 'Polarity')
    expect(shown()).toEqual(['sample_item_name', 'index', 'polarity'])
    await clickOption(wrapper, '#')
    expect(shown()).toEqual(['sample_item_name', 'polarity'])
  })

  // A layout brought back to the server's defaults clears the stored one
  // rather than leaving the earlier layout to come back on the next load
  // (mascope#4088).
  describe('back at the defaults', () => {
    const STORAGE_KEY = 'mascope.browser.sample.tableConfig'
    const stored = () => JSON.parse(localStorage.getItem(STORAGE_KEY))

    it('stores nothing after a column is picked and unpicked', async () => {
      const wrapper = await mountReal()
      await clickOption(wrapper, 'Polarity')
      await nextTick()
      expect(stored().columns.map(({ field }) => field)).toContain('polarity')
      await clickOption(wrapper, 'Polarity')
      await nextTick()
      expect(shown()).toEqual(['sample_item_name', 'index'])
      expect(localStorage.getItem(STORAGE_KEY)).toBeNull()
    })

    it('stores nothing after the sort goes back to the default', async () => {
      await mountReal()
      mocks.customizer.config.sortField = 'polarity'
      await nextTick()
      expect(stored().sortField).toBe('polarity')
      mocks.customizer.config.sortField = 'index'
      await nextTick()
      expect(localStorage.getItem(STORAGE_KEY)).toBeNull()
    })

    it('shows the defaults on the next load, not the earlier layout', async () => {
      const wrapper = await mountReal()
      await clickOption(wrapper, 'Polarity')
      await nextTick()
      await clickOption(wrapper, 'Polarity')
      await nextTick()
      wrapper.unmount()
      document.body.innerHTML = ''
      mocks.app = reactive({ data: { sample: { list: [] } } })
      mocks.customizer = reactive({ config: {}, popover: null, show: vi.fn() })
      await mountReal()
      expect(shown()).toEqual(['sample_item_name', 'index'])
    })

    it('still restores a layout stored away from the defaults', async () => {
      const wrapper = await mountReal()
      await clickOption(wrapper, 'Polarity')
      await nextTick()
      wrapper.unmount()
      document.body.innerHTML = ''
      mocks.app = reactive({ data: { sample: { list: [] } } })
      mocks.customizer = reactive({ config: {}, popover: null, show: vi.fn() })
      await mountReal()
      expect(shown()).toEqual(['sample_item_name', 'index', 'polarity'])
    })
  })

  // Reset hands the table the server's defaults as a copy of its own: a
  // layout change after it is still saved (mascope#4054).
  describe('after Reset', () => {
    const STORAGE_KEY = 'mascope.browser.sample.tableConfig'
    const stored = () => JSON.parse(localStorage.getItem(STORAGE_KEY))

    async function reset(wrapper) {
      const button = wrapper
        .findAllComponents({ name: 'Button' })
        .find((b) => b.attributes('label') === 'Reset')
      button.vm.$emit('click')
      await nextTick()
    }

    it('saves a column picked next', async () => {
      const wrapper = await mountReal()
      await clickOption(wrapper, 'Polarity')
      expect(stored().columns.map(({ field }) => field)).toContain('polarity')
      await reset(wrapper)
      expect(localStorage.getItem(STORAGE_KEY)).toBeNull()
      expect(shown()).toEqual(['sample_item_name', 'index'])
      await clickOption(wrapper, 'Polarity')
      await nextTick()
      expect(shown()).toEqual(['sample_item_name', 'index', 'polarity'])
      expect(stored().columns.map(({ field }) => field)).toEqual([
        'sample_item_name',
        'index',
        'polarity'
      ])
    })

    it('saves a sort changed next', async () => {
      const wrapper = await mountReal()
      await reset(wrapper)
      mocks.customizer.config.sortField = 'polarity'
      await nextTick()
      expect(stored().sortField).toBe('polarity')
    })

    it('can be pressed again to undo a change made after it', async () => {
      const wrapper = await mountReal()
      await reset(wrapper)
      await clickOption(wrapper, 'Polarity')
      await reset(wrapper)
      expect(shown()).toEqual(['sample_item_name', 'index'])
    })
  })
})

// The shared acquisition metadata fields are offered from the registry, typed,
// beside the batch annotations: one nobody has filled in can be shown to fill
// it in. The samples' `acquisition_metadata` object is no column of its own.
describe('shared acquisition metadata columns in the customizer', () => {
  const FIELDS = [
    { key: 'site', label: 'Site', type: 'text' },
    { key: 'depth', label: 'Depth', type: 'number', unit: 'm' },
    { key: 'old', label: 'Old', type: 'text', retired: true }
  ]
  const WITH_METADATA = [
    {
      index: 1,
      sample_item_name: 'Run',
      sample_item_attributes: { site: 'annotation' },
      acquisition_metadata: { depth: 2 }
    }
  ]

  it('offers every field the registry has, typed, beside an annotation of the same name', async () => {
    mocks.app.data.metadataField = { list: FIELDS }
    const wrapper = await mountCustomizer(WITH_METADATA)
    const options = wrapper.findComponent(ListboxStub).props('options')
    const shared = options.filter(({ kind }) => kind === 'metadata')
    expect(shared).toEqual([
      { field: 'acquisition_metadata.site', kind: 'metadata', label: 'Site', type: 'text' },
      { field: 'acquisition_metadata.depth', kind: 'metadata', label: 'Depth (m)', type: 'number' }
    ])
    expect(options.find(({ field, kind }) => field === 'site' && kind === 'custom')).toBeTruthy()
    expect(options.find(({ field }) => field === 'acquisition_metadata')).toBeUndefined()
  })

  it('offers a key a sample carries as text where the registry lacks it', async () => {
    const wrapper = await mountCustomizer(WITH_METADATA)
    const options = wrapper.findComponent(ListboxStub).props('options')
    expect(options.filter(({ kind }) => kind === 'metadata')).toEqual([
      { field: 'acquisition_metadata.depth', kind: 'metadata', label: 'depth', type: 'text' }
    ])
  })
})
