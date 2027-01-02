import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive, provide, inject, h } from 'vue'
import PrimeVue from 'primevue/config'
import Column from 'primevue/column'
import DataTable from 'primevue/datatable'

// The sample table marks the row of a sample whose file holds MS2 groups,
// beside its name, and its header says how many of the batch's samples do.
// The MS2 column itself is a field of the listing, named in the customizer
// and left out of the default columns (SampleTableCustomizer.spec.js).

const mocks = vi.hoisted(() => ({
  app: null,
  customizer: null,
  sampleMenu: null,
  downloads: null
}))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/runtime', () => ({ runtime: { config: {}, meta: {} } }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))
vi.mock('@/lib/dialogs', () => ({ DialogSampleOp: true, DialogCalibration: true }))
vi.mock('@/lib/base', () => ({
  BaseTabbedPanel: {
    name: 'BaseTabbedPanel',
    props: ['label', 'actions'],
    data: () => ({ actionsButton: 'the-button' }),
    template:
      '<div class="panel"><h2 class="label">{{ label }}</h2><slot name="menu" /><slot /></div>'
  },
  BaseMatchTag: { props: ['tooltip'], template: '<span class="match-tag" :data-tip="tooltip" />' }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useBatchContextMenu: () => ({ downloadEntries: mocks.downloads }),
  useBatchStatus: () => ({ config: {} }),
  useCustomizerPopover: () => mocks.customizer,
  useSampleContextMenu: () => mocks.sampleMenu,
  useSampleScroller: () => ({ bind: vi.fn() }),
  useAcquisitionMetadata: () => ({ canWrite: () => false, write: vi.fn() })
}))

import SampleTable from '@/lib/panes/PaneBrowserSample/SampleTable.vue'
import { MARKUP_NAME, renderedHelp } from './helpCard.js'
import { keysReachingRow } from '../../menuKeys'

const SAMPLES = [
  { sample_item_id: 's-1', sample_batch_id: 'b-1', sample_item_name: 'Blank', ms2_group_count: 0 },
  { sample_item_id: 's-2', sample_batch_id: 'b-1', sample_item_name: 'Run', ms2_group_count: 3 },
  { sample_item_id: 's-3', sample_batch_id: 'b-1', sample_item_name: 'Old' }
]

function makeApp(list) {
  return reactive({
    data: {
      batch: { focused: { sample_batch_id: 'b-1', sample_batch_name: 'B' }, focusedId: 'b-1' },
      sample: { list, inScope: list, selected: [], pending: false, error: null },
      batchPeakSampleStatus: null
    },
    ui: {
      density: { rowHeight: vi.fn((px) => px) },
      scope: { active: null },
      split: { top: 50 },
      help: { right: () => ({}), docUrl: () => '' }
    }
  })
}

// One copy of the columns per row: the row is provided to the Column stub,
// which renders its body for it.
const Row = {
  props: ['row'],
  setup(props, { slots }) {
    provide('row', props.row)
    return () => h('div', { class: 'row', id: props.row.sample_item_id }, slots.default?.())
  }
}
const ColumnStub = {
  props: ['field', 'columnKey'],
  setup(props, { slots }) {
    const row = inject('row')
    return () =>
      h('div', { class: 'cell', 'data-key': props.columnKey, 'data-field': props.field }, [
        slots.header ? h('span', { class: 'head' }, slots.header()) : null,
        slots.body?.({ data: row })
      ])
  }
}

const DataTableStub = {
  props: ['value'],
  data: () => ({ processedData: null }),
  emits: ['filter', 'rowContextmenu'],
  components: { Row },
  template:
    '<div class="table"><Row v-for="r in value" :key="r.sample_item_id" :row="r"><slot /></Row></div>'
}
const InputTextStub = {
  props: ['modelValue'],
  emits: ['update:modelValue'],
  template: '<input class="search" />'
}

function mountTable(
  list = SAMPLES,
  columns = ['sample_item_name'],
  { edit = () => {}, fields = [], stubs = {}, plugins = [] } = {}
) {
  mocks.app = makeApp(list)
  mocks.app.data.metadataField = { list: fields }
  edit(mocks.app)
  mocks.sampleMenu = { dialog: { op: null, calibration: false }, row: null, onClick: vi.fn() }
  mocks.downloads = vi.fn((batch) => [{ label: 'Raw files', batch }])
  mocks.customizer = reactive({
    show: vi.fn(),
    config: {
      columns: columns.map((column) =>
        typeof column === 'string' ? { field: column, kind: 'standard', label: column } : column
      )
    }
  })
  return mount(SampleTable, {
    global: {
      plugins,
      directives: { tooltip: (el, { value }) => el.setAttribute('data-tooltip', value?.value) },
      stubs: {
        DataTable: DataTableStub,
        Column: ColumnStub,
        IconField: { template: '<span><slot /></span>' },
        InputIcon: true,
        InputText: InputTextStub,
        SampleTableCustomizer: true,
        SampleContextMenu: true,
        ...stubs
      }
    }
  })
}

const marker = (wrapper, id) => wrapper.find(`#${id} [data-key="sample_item_name"] .ms2-marker`)

describe('the MS2 marker', () => {
  it('marks the sample that holds groups, with their count in the tooltip', () => {
    const wrapper = mountTable()
    const tag = marker(wrapper, 's-2')
    expect(tag.exists()).toBe(true)
    expect(tag.text()).toBe('MS2')
    expect(tag.attributes('data-tooltip')).toBe('3 MS2 groups')
  })

  it('marks no sample that holds none, or whose listing says nothing', () => {
    const wrapper = mountTable()
    expect(marker(wrapper, 's-1').exists()).toBe(false)
    expect(marker(wrapper, 's-3').exists()).toBe(false)
  })

  it('stands beside the name only, not in another column', () => {
    const wrapper = mountTable(SAMPLES, ['sample_item_name', 'ms2_group_count'])
    expect(wrapper.findAll('#s-2 .ms2-marker')).toHaveLength(1)
    expect(wrapper.find('#s-2 [data-key="ms2_group_count"]').text()).toBe('3')
  })
})

describe('the samples header', () => {
  it("says how many of the batch's samples hold MS2", () => {
    expect(mountTable().find('.label').text()).toBe('Samples (3, 1 with MS2)')
  })

  it('reads as before for a batch without MS2', () => {
    const list = SAMPLES.map((sample) => ({ ...sample, ms2_group_count: 0 }))
    expect(mountTable(list).find('.label').text()).toBe('Samples (3)')
  })

  it('counts the rows a search leaves beside the MS2 count', async () => {
    const wrapper = mountTable()
    await wrapper.findComponent(InputTextStub).vm.$emit('update:modelValue', 'Run')
    await wrapper.findComponent(DataTableStub).vm.$emit('filter', { filteredValue: [SAMPLES[1]] })
    expect(wrapper.find('.label').text()).toBe('Samples (1/3, 1 with MS2)')
  })
})

// The virtual scroller slices rows by a fixed height, which the density moves.
describe('the row height', () => {
  it("asks the density for the virtual scroller's row height", () => {
    mountTable()
    expect(mocks.app.ui.density.rowHeight).toHaveBeenCalledWith(35.74)
  })
})

// The table fills the browser pane's body, which is as tall as its splitter
// row; no height is worked out from the window.
describe('the table height', () => {
  it('fills the pane', () => {
    const wrapper = mountTable()
    expect(wrapper.findComponent(DataTableStub).vm.$attrs.scrollHeight).toBe('flex')
  })
})

describe('the help card', () => {
  it('shows the name of the batch as text, not as markup', () => {
    const right = vi.fn(() => ({}))
    mountTable(SAMPLES, ['sample_item_name'], {
      edit: (app) => {
        app.data.batch.focused.sample_batch_name = MARKUP_NAME
        app.ui.help.right = right
      }
    })
    const card = renderedHelp(right)
    expect(card.textContent).toContain(`(${MARKUP_NAME})`)
    expect(card.querySelector('b, img')).toBeNull()
  })
})

// A window brushed on the scope strip hides the samples outside it: the table
// lists the sample store's samples of the scope (stores/ui/scope.js).
describe('the window of the scope strip', () => {
  const WINDOW = { t0: '2026-01-01T10:00:00Z', t1: '2026-01-01T10:30:00Z' }

  it('lists the samples inside it alone', async () => {
    const wrapper = mountTable()
    mocks.app.ui.scope.active = WINDOW
    mocks.app.data.sample.inScope = [SAMPLES[1]]
    await nextTick()

    expect(wrapper.findAll('.table .row').map((row) => row.attributes('id'))).toEqual(['s-2'])
  })

  it('says so when no sample starts inside it', async () => {
    const wrapper = mountTable()
    mocks.app.ui.scope.active = WINDOW
    mocks.app.data.sample.inScope = []
    await nextTick()

    expect(wrapper.find('.table').exists()).toBe(false)
    expect(wrapper.find('[data-testid="no-samples-in-window"]').exists()).toBe(true)
  })
})

// The match tag's tooltip names the sample's total peak intensity in the unit
// the backend serves on the sample row, and no unit where it serves none.
describe('the match tooltip', () => {
  const tip = (wrapper, id) =>
    wrapper.find(`#${id} [data-key="match"] .match-tag`).attributes('data-tip')
  const matched = (id, units) => ({
    sample_item_id: id,
    sample_batch_id: 'b-1',
    sample_item_name: id,
    match: { match_score: 0.9, match_category: 3, sample_peak_intensity_sum: 1200 },
    intensity_units: units
  })

  it("names the total peak intensity in each sample's own unit", () => {
    const wrapper = mountTable([
      matched('s-o', { intensity: 'counts' }),
      matched('s-t', { intensity: 'ions/s·ns' })
    ])
    expect(tip(wrapper, 's-o')).toMatch(/^Total peak intensity: .+ counts$/)
    expect(tip(wrapper, 's-t')).toMatch(/^Total peak intensity: .+ ions\/s·ns$/)
  })

  it('names no unit for a sample served none', () => {
    const wrapper = mountTable([matched('s-n', undefined)])
    expect(tip(wrapper, 's-n')).toMatch(/^Total peak intensity: [^ ]+$/)
    expect(tip(wrapper, 's-n')).not.toContain('cps')
  })
})

// A shared acquisition metadata column: one cell per row reading the sample's
// value, sortable on the path to it, headed by the registry's label as it is
// now rather than the one the stored layout kept.
describe('a shared acquisition metadata column', () => {
  const column = {
    field: 'acquisition_metadata.depth',
    kind: 'metadata',
    label: 'Depth (old label)',
    type: 'number'
  }
  const list = [
    { ...SAMPLES[0], sample_file_id: 'f-1', acquisition_metadata: { depth: 2.5 } },
    { ...SAMPLES[1], sample_file_id: 'f-2', acquisition_metadata: {} }
  ]
  const fields = [{ key: 'depth', label: 'Depth', type: 'number', unit: 'm' }]
  const cell = (wrapper, id) => wrapper.find(`#${id} [data-key="acquisition_metadata.depth"]`)

  it("shows each sample's value in its row", () => {
    const wrapper = mountTable(list, [column], { fields })
    expect(cell(wrapper, 's-1').find('.metadata-value').text()).toBe('2.5')
    expect(cell(wrapper, 's-2').find('.metadata-value').text()).toBe('')
    expect(cell(wrapper, 's-1').attributes('data-field')).toBe('acquisition_metadata.depth')
  })

  it("is headed by the registry's label and unit, marked as shared", () => {
    const head = cell(mountTable(list, [column], { fields }), 's-1').find('.head')
    expect(head.text()).toBe('Depth (m)')
    expect(head.find('.ph-link-simple').attributes('data-tooltip')).toMatch(/raw file/)
  })

  it('keeps the stored label for a field the registry no longer has', () => {
    const head = cell(mountTable(list, [column]), 's-1').find('.head')
    expect(head.text()).toBe('Depth (old label)')
  })
})

// A click on a cell selects the sample, by PrimeVue's own row click: nothing in
// the cells may take it. PrimeVue's table and columns are the real ones here,
// without the virtual scroller, which draws no row in a DOM without layout.
describe('a click on a row', () => {
  const ATTRIBUTE = { field: 'site', kind: 'custom', label: 'Site' }
  const list = SAMPLES.map((sample) => ({ ...sample, sample_item_attributes: { site: 'North' } }))
  const clicks = (samples = list) => {
    const wrapper = mountTable(samples, ['sample_item_name', ATTRIBUTE], {
      stubs: {
        DataTable: { extends: DataTable, computed: { virtualScrollerDisabled: () => true } },
        Column
      },
      plugins: [PrimeVue]
    })
    const row = (id) => wrapper.get(`tr#${id}`)
    return { wrapper, row, cell: (id, n) => row(id).findAll('td')[n] }
  }
  const selected = () => mocks.app.data.sample.selected.map(({ sample_item_id }) => sample_item_id)

  it.each([
    ['name', 2, 'Run'],
    ['custom attribute', 3, 'North']
  ])('on its %s cell selects the sample', async (_, n, text) => {
    const { cell } = clicks()
    expect(cell('s-2', n).text()).toContain(text)
    expect(cell('s-2', n).find('button').exists()).toBe(false)
    await cell('s-2', n).trigger('click')
    expect(selected()).toEqual(['s-2'])
  })

  // The value sits in `.field-row > span`, which style.css gives the "..." of a
  // text too long for its column.
  it.each([
    ['name', 2, 'Run'],
    ['custom attribute', 3, 'North']
  ])('on the text of the %s itself selects the sample', async (_, n, text) => {
    const { cell } = clicks()
    const value = cell('s-2', n).get('.field.field-row > span')
    expect(value.text()).toContain(text)
    await value.trigger('click')
    expect(selected()).toEqual(['s-2'])
  })

  it('selects more samples with Ctrl and with Shift', async () => {
    const { cell } = clicks()
    await cell('s-1', 2).get('span').trigger('click')
    await cell('s-3', 2).get('span').trigger('click', { ctrlKey: true })
    expect(selected()).toEqual(['s-1', 's-3'])
    await cell('s-1', 2).get('span').trigger('click')
    await cell('s-3', 2).get('span').trigger('click', { shiftKey: true })
    expect(selected()).toEqual(['s-1', 's-2', 's-3'])
  })

  it('on a calibration badge that opens nothing selects the sample', async () => {
    const { cell } = clicks()
    await cell('s-2', 1).get('.ph-scales').trigger('click')
    expect(selected()).toEqual(['s-2'])
    expect(mocks.sampleMenu.dialog.calibration).toBe(false)
  })

  it('on a calibration badge that opens the dialog does only that', async () => {
    const { cell } = clicks(
      list.map((sample) => ({ ...sample, mz_calibration: { status: 'failed' } }))
    )
    await cell('s-2', 1).get('.ph-scales').trigger('click')
    expect(selected()).toEqual([])
    expect(mocks.sampleMenu.row.sample_item_id).toBe('s-2')
    expect(mocks.sampleMenu.dialog.calibration).toBe(true)
  })
})

// A row's menu: a right-click, the menu key or Shift+F10 on the row, and the
// "..." at its end all hand the same sample to the same menu store.
describe("a row's menu", () => {
  const button = (wrapper, id) => wrapper.get(`#${id} [data-key="actions"] button`)

  it('opens from the "..." at the end of the row, as from a right-click', async () => {
    const wrapper = mountTable()
    expect(button(wrapper, 's-2').attributes('aria-label')).toBe('Actions for sample Run')
    expect(button(wrapper, 's-2').attributes('tabindex')).toBe('-1')

    await button(wrapper, 's-2').trigger('click')
    const originalEvent = new MouseEvent('contextmenu', { cancelable: true })
    await wrapper
      .findComponent(DataTableStub)
      .vm.$emit('rowContextmenu', { data: SAMPLES[1], originalEvent })

    const [[pressed], [clicked]] = mocks.sampleMenu.onClick.mock.calls
    expect(pressed.data).toEqual(SAMPLES[1])
    expect(pressed.originalEvent.type).toBe('contextmenu')
    expect(clicked).toEqual({ data: SAMPLES[1], originalEvent })
    expect(originalEvent.defaultPrevented).toBe(true)
  })

  // A table wider than its pane scrolls its columns under the button, and the
  // column menu neither moves it nor lists it.
  it('has its button held at the right edge, out of the column order', () => {
    const cell = mountTable().get('#s-2 .cell:last-child')
    expect(cell.attributes('data-key')).toBe('actions')
    expect(cell.attributes()).toMatchObject({
      frozen: '',
      alignfrozen: 'right',
      reorderablecolumn: 'false'
    })
  })

  it('opens under the row on the menu key', async () => {
    const wrapper = mountTable()
    const row = document.createElement('tr')
    row.getBoundingClientRect = () => ({ left: 10, bottom: 80 })
    const originalEvent = new MouseEvent('contextmenu', { clientY: 900 })
    row.dispatchEvent(originalEvent)
    await wrapper
      .findComponent(DataTableStub)
      .vm.$emit('rowContextmenu', { data: SAMPLES[0], originalEvent })

    expect(mocks.sampleMenu.onClick.mock.calls[0][0].originalEvent.clientY).toBe(80)
  })

  it('keeps the menu keys from the row, which would cancel them', () => {
    const table = mountTable().findComponent(DataTableStub).element
    expect(keysReachingRow(table)).toEqual(['F10', 'ArrowDown'])
  })

  it('is off with the reason while the batch is processed', () => {
    const wrapper = mountTable(SAMPLES, ['sample_item_name'], {
      edit: (app) => {
        app.data.batch.focused.status = 'processing'
      }
    })
    expect(button(wrapper, 's-2').element.disabled).toBe(true)
  })
})

describe("the table's own actions", () => {
  const actionsOf = (wrapper) => wrapper.findComponent({ name: 'BaseTabbedPanel' }).props('actions')
  const action = (wrapper, name) => actionsOf(wrapper).entries.find(({ label }) => label === name)

  it('select every sample the search leaves', async () => {
    const wrapper = mountTable()
    wrapper.findComponent(DataTableStub).vm.processedData = [SAMPLES[1]]
    action(wrapper, 'Select all samples').command()
    expect(mocks.app.data.sample.selected).toEqual([SAMPLES[1]])

    expect(action(wrapper, 'Select all samples').disabled).toBe(false)
    await wrapper.findComponent(DataTableStub).vm.$emit('filter', { filteredValue: [] })
    expect(action(wrapper, 'Select all samples').disabled).toBe(true)
  })

  it('open the column list at the "...", on a click it does not take as one outside', () => {
    const originalEvent = { stopPropagation: vi.fn() }
    action(mountTable(), 'Choose columns').command({ originalEvent })
    expect(originalEvent.stopPropagation).toHaveBeenCalled()
    expect(mocks.customizer.show).toHaveBeenCalledWith({ currentTarget: 'the-button' })
  })

  it("download the open batch, by the batch menu's own entries", () => {
    const wrapper = mountTable()
    const download = action(wrapper, 'Download batch')
    expect(download.items).toEqual([{ label: 'Raw files', batch: mocks.app.data.batch.focused }])
    expect(download.disabled).toBe(false)
  })

  // PrimeVue opens the submenu of an entry that is off, and the keys run it.
  it('say why they download nothing while the batch is processed, and hold no download', () => {
    const wrapper = mountTable(SAMPLES, ['sample_item_name'], {
      edit: (app) => {
        app.data.batch.focused.status = 'processing'
      }
    })
    const download = action(wrapper, 'Download batch')
    expect(download.disabled).toBe(true)
    expect(download.disabledReason).toMatch(/being processed/)
    expect(download.items).toBeUndefined()
  })
})
