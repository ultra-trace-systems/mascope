import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive, provide, inject, h } from 'vue'

// The sample table marks the row of a sample whose file holds MS2 groups,
// beside its name, and its header says how many of the batch's samples do.
// The MS2 column itself is a field of the listing, named in the customizer
// and left out of the default columns (SampleTableCustomizer.spec.js).

const mocks = vi.hoisted(() => ({ app: null, customizer: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/runtime', () => ({ runtime: { config: {}, meta: {} } }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))
vi.mock('@/lib/dialogs', () => ({ DialogSampleOp: true, DialogCalibration: true }))
vi.mock('@/lib/base', () => ({
  BaseTabbedPanel: {
    props: ['label'],
    template:
      '<div class="panel"><h2 class="label">{{ label }}</h2><slot name="menu" /><slot /></div>'
  },
  BaseMatchTag: { props: ['tooltip'], template: '<span class="match-tag" :data-tip="tooltip" />' },
  BaseCopyableField: { props: ['field'], template: '<span class="value">{{ field }}</span>' }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores', () => ({
  useBatchStatus: () => ({ config: {} }),
  useCustomizerPopover: () => mocks.customizer,
  useSampleContextMenu: () => ({ dialog: { op: null, calibration: false }, row: null }),
  useSampleScroller: () => ({ bind: vi.fn() }),
  useAcquisitionMetadata: () => ({ canWrite: () => false, write: vi.fn() })
}))

import SampleTable from '@/lib/panes/PaneBrowserSample/SampleTable.vue'
import { MARKUP_NAME, renderedHelp } from './helpCard.js'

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
  emits: ['filter'],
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
  { edit = () => {}, fields = [] } = {}
) {
  mocks.app = makeApp(list)
  mocks.app.data.metadataField = { list: fields }
  edit(mocks.app)
  mocks.customizer = reactive({
    config: {
      columns: columns.map((column) =>
        typeof column === 'string' ? { field: column, kind: 'standard', label: column } : column
      )
    }
  })
  return mount(SampleTable, {
    global: {
      directives: { tooltip: (el, { value }) => el.setAttribute('data-tooltip', value?.value) },
      stubs: {
        DataTable: DataTableStub,
        Column: ColumnStub,
        IconField: { template: '<span><slot /></span>' },
        InputIcon: true,
        InputText: InputTextStub,
        SampleTableCustomizer: true,
        SampleContextMenu: true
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
    expect(wrapper.find('#s-2 [data-key="ms2_group_count"] .value').text()).toBe('3')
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
