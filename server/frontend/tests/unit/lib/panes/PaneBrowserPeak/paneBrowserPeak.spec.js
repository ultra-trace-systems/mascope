import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { inject, provide, reactive } from 'vue'

// The Peak Browser's assignment column, with peak-centric assignment on: the
// committed formula beside a mark for the stage that found it, which says on
// hover where the row came from in words rather than as the API's value.

vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

vi.mock('@/lib/panes/PaneBrowserPeak/stores', () => ({
  usePeakScroller: () => ({ bind: () => {}, sortField: null, sortOrder: null, setSort: () => {} })
}))

vi.mock('@/lib/base', () => ({
  BaseLoadError: { template: '<div class="load-error" />' },
  BaseTierTag: {
    props: ['tier', 'evidence', 'role', 'source', 'claimed'],
    template: '<span class="tier" :data-claimed="String(claimed)" />'
  }
}))

// The table hands its rows to its columns, and each column renders its body
// slot once per row, so a cell's markup is reachable without PrimeVue.
const ROWS = Symbol('rows')
const DataTableStub = {
  name: 'DataTableStub',
  props: ['value'],
  setup(props) {
    provide(ROWS, props)
  },
  template: '<div class="table"><slot /></div>'
}
const ColumnStub = {
  props: ['header', 'field'],
  setup() {
    return { table: inject(ROWS) }
  },
  template:
    '<div class="column" :data-header="header">' +
    '<div v-for="(row, i) in table.value" :key="i" class="cell">' +
    '<slot name="body" :data="row" /></div></div>'
}

const { default: PaneBrowserPeak } = await import('@/lib/panes/PaneBrowserPeak/PaneBrowserPeak.vue')

function makeApp(assignmentsByPeak) {
  return reactive({
    ui: { density: { rowHeight: vi.fn((px) => px) }, help: { top: () => ({}), docUrl: () => '' } },
    data: {
      sample: { focusedId: 's-1' },
      match: { collection: { focusedId: null } },
      peak: {
        list: [
          { peak_id: 1, mz: 100.1, height: 10, match: [] },
          { peak_id: 2, mz: 200.2, height: 20, match: [] },
          { peak_id: 3, mz: 300.3, height: 30, match: [] }
        ],
        pending: false,
        error: null,
        focused: null,
        focusedId: null,
        segments: null
      },
      peakAssignment: {
        peak: {
          run: { peak_assignment_run_id: 'run-1' },
          tierCounts: { assigned: 0, candidate: 0, below_assignability: 0, unassigned: 0 },
          forPeak: (id) => assignmentsByPeak[id] ?? null
        }
      }
    }
  })
}

function mountPane({ Button = true } = {}) {
  const record = (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '')
  return mount(PaneBrowserPeak, {
    global: {
      stubs: {
        Panel: { template: '<div class="panel"><slot /></div>' },
        TabMenu: true,
        DataTable: DataTableStub,
        Column: ColumnStub,
        Button,
        ProgressSpinner: true
      },
      directives: { tooltip: { mounted: record, updated: record } }
    }
  })
}

let wrapper

beforeEach(() => {
  app = makeApp({
    1: { assigned_formula: 'C6H12O6', tier: 'assigned', source: 'database' },
    2: { assigned_formula: 'C7H8', tier: 'candidate', source: 'untargeted' },
    3: { assigned_formula: 'C4H4', tier: 'candidate', source: 'manual' }
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('PaneBrowserPeak source mark', () => {
  it('says on hover where the formula came from, in words', () => {
    wrapper = mountPane()
    const marks = wrapper.findAll('.source-icon')

    expect(marks.map((mark) => mark.attributes('data-tooltip'))).toEqual([
      'Matched from a target or reference list',
      'Found by the formula search'
    ])
  })

  it('marks only the two engine stages', () => {
    // A hand-curated row's mark is the tier chip's; this column adds none.
    wrapper = mountPane()

    expect(wrapper.findAll('.assignment-cell')).toHaveLength(3)
    expect(wrapper.findAll('.source-icon')).toHaveLength(2)
  })

  it('tells the tier chip of a line its M0 claimed, which nobody assigned', () => {
    app.data.peakAssignment.peak.forPeak = (id) => ({
      assigned_formula: 'C4H4',
      tier: 'candidate',
      source: 'manual',
      role: 'iso_child',
      manual_action: id === 3 ? 'claim_isotope_peak' : 'set_assignment'
    })
    wrapper = mountPane()
    expect(wrapper.findAll('.tier').map((chip) => chip.attributes('data-claimed'))).toEqual([
      'false',
      'false',
      'true'
    ])
  })
})

// The peak list sets each row's height itself, so the density moves both that
// height and the virtual scroller's slice of it.
describe('PaneBrowserPeak row height', () => {
  it('takes the row and the scroller heights from the density', () => {
    app.ui.density.rowHeight = vi.fn((px) => px - 6.5)
    wrapper = mountPane()

    expect(app.ui.density.rowHeight).toHaveBeenCalledWith(35.5)
    expect(app.ui.density.rowHeight).toHaveBeenCalledWith(36)
    expect(wrapper.find('.table').attributes('style')).toContain('--peak-row-h: 29.5px')
  })
})

// The ledger fills its browser pane's body, which is as tall as the Sample
// tab's bottom row: it takes no height, and none is worked out for it.
describe('PaneBrowserPeak height', () => {
  it('fills the pane', () => {
    const wrapper = mountPane()

    expect(PaneBrowserPeak.props ?? {}).not.toHaveProperty('height')
    expect(wrapper.findComponent({ name: 'DataTableStub' }).vm.$attrs.scrollHeight).toBe('flex')
  })
})

// A matched isotope's button opens its match in a collection that matched it:
// the focused one where it is among them, else the first (lib/matchCollections.js,
// the rule Open match on a ledger row shares, MAS-1772).
describe('PaneBrowserPeak formula buttons', () => {
  const MATCH = {
    target_ion_id: 'ti-1',
    target_isotope_id: 'iso-1',
    target_isotope_formula: 'NO3-',
    target_ion_formula: 'NO3-',
    target_compound_formula: 'HNO3',
    ionization_mechanism_id: 'm-1',
    target_collection_ids: ['tc-1', 'tc-2']
  }
  const ButtonStub = {
    emits: ['click'],
    template: '<button class="formula-button" @click="$emit(\'click\')"><slot /></button>'
  }
  const open = async (focusedId) => {
    app.data.peak.list = [{ peak_id: 1, mz: 62.99, height: 10, match: [MATCH] }]
    app.data.match = { collection: { focusedId }, visualized: { set: vi.fn() } }
    app.data.ionization = { mechanism: { list: [] } }
    app.ui.tab = { active: 'sample' }
    wrapper = mountPane({ Button: ButtonStub })
    await wrapper.get('.formula-buttons .formula-button').trigger('click')
    return app.data.match.visualized.set.mock.calls[0][0]
  }

  it('opens the match in the focused collection where it matched', async () => {
    expect(await open('tc-2')).toEqual({
      sampleId: 's-1',
      ionId: 'ti-1',
      collectionId: 'tc-2',
      isotopeId: 'iso-1'
    })
  })

  it('opens it in the first collection that matched where the focused one did not', async () => {
    expect((await open('tc-9')).collectionId).toBe('tc-1')
  })
})
