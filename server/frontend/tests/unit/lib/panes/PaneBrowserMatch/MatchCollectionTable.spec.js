import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick, reactive, provide, inject, h } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import PrimeVue from 'primevue/config'
import Tooltip from 'primevue/tooltip'

// The lower-left pane lists the target collections of the open batch. With no
// batch open it says what it is for and how it fills, and the create button
// spells itself out above an empty list rather than hiding behind the icon it
// uses beside a full one.

const mocks = vi.hoisted(() => ({ app: null, menu: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))

vi.mock('@/lib/base', () => ({
  BaseEmptyState: {
    props: ['icon', 'title', 'hint'],
    template:
      '<div class="empty-state"><strong class="title">{{ title }}</strong><span class="hint">{{ hint }}</span><slot name="actions" /></div>'
  },
  BaseTabbedPanel: {
    name: 'BaseTabbedPanel',
    props: ['label', 'icon', 'count'],
    template: '<div class="panel"><slot name="menu" /><slot /></div>'
  },
  BaseMatchTag: { props: ['tooltip'], template: '<span class="match-tag" :data-tip="tooltip" />' },
  BaseCopyableField: true
}))

vi.mock('@/lib/panes/PaneBrowserMatch/stores', () => ({
  useCollectionContextMenu: () =>
    (mocks.menu = {
      entries: { value: [] },
      selection: null,
      dialog: { op: null },
      onClick: vi.fn()
    })
}))

vi.mock('@/lib/panes/PaneBrowserMatch/MatchCollectionContextMenu.vue', () => ({
  default: { template: '<div />' }
}))

import { keysReachingRow } from '../../menuKeys'
import { useCollectionTable } from '@/lib/panes/PaneBrowserMatch/stores/collectionTable'
import MatchCollectionTable from '@/lib/panes/PaneBrowserMatch/MatchCollectionTable.vue'

beforeEach(() => {
  setActivePinia(createPinia())
})

const BATCH = { sample_batch_id: 'sb-1', sample_batch_name: 'Batch 1' }
const COLLECTION = {
  target_collection_id: 'tc-1',
  target_collection_name: 'Targets',
  target_collection_type: 'Target',
  workspace_id: 'ws-1',
  match: null
}

function makeApp({ batch = null, collections = [] } = {}) {
  return reactive({
    data: {
      batch: { focused: batch },
      sample: { focused: null, unfocus: vi.fn() },
      workspace: { list: [] },
      match: {
        collection: {
          list: collections,
          focused: null,
          pending: false,
          error: null,
          load: vi.fn()
        }
      }
    },
    ui: {
      density: { rowHeight: vi.fn((px) => px) },
      help: { right: () => ({}), docUrl: (path = '') => `/docs/${path}` }
    }
  })
}

// The real PrimeVue Button, since the label and its name are what is under
// test; the table itself is not.
const mountTable = () =>
  mount(MatchCollectionTable, {
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: Tooltip },
      stubs: {
        // The table decides when its #empty slot shows (no rows, or none the
        // search left); the stub always renders it, so what the pane puts
        // in it is what these tests read.
        DataTable: {
          name: 'DataTable',
          emits: ['rowContextmenu'],
          template: '<div class="datatable"><slot name="empty" /><slot /></div>'
        },
        Column: true
      }
    }
  })

const createButton = (wrapper) => wrapper.get('button[aria-label="Create target collection"]')

describe('the collection pane with no batch open', () => {
  beforeEach(() => {
    mocks.app = makeApp()
  })

  it('says what it is for and how it fills, in place of the table', () => {
    const wrapper = mountTable()

    expect(wrapper.find('.datatable').exists()).toBe(false)
    expect(wrapper.get('.empty-state .title').text()).toBe(
      'Select a batch to see its target collections'
    )
    expect(wrapper.get('.empty-state .hint').text()).toMatch(/sample browser/)
  })

  // The pane is headed by its name. The batch or sample the collections are
  // matched in is the top bar's breadcrumb's to say (MAS-155), so the header
  // carries no chain, and no count until a batch is open.
  it('is headed by its name, with no count', () => {
    const panel = mountTable().getComponent({ name: 'BaseTabbedPanel' })

    expect(panel.props('label')).toBe('Target collections')
    expect(panel.props('icon')).toBe('pi ph ph-crosshair')
    expect(panel.props('count')).toBeNull()
  })

  it('shows the table once a batch is open, and counts its collections', async () => {
    const wrapper = mountTable()

    mocks.app.data.batch.focused = BATCH
    mocks.app.data.match.collection.list = [COLLECTION]
    await wrapper.vm.$nextTick()

    expect(wrapper.find('.datatable').exists()).toBe(true)
    expect(wrapper.find('.empty-state .title').text()).not.toMatch(/Select a batch/)
    const panel = wrapper.getComponent({ name: 'BaseTabbedPanel' })
    expect(panel.props('label')).toBe('Target collections')
    expect(panel.props('count')).toBe('1')
    expect(wrapper.text()).not.toContain(BATCH.sample_batch_name)

    // No count while the list is loading: it would be the last batch's.
    mocks.app.data.match.collection.pending = true
    await wrapper.vm.$nextTick()
    expect(panel.props('count')).toBeNull()
  })
})

describe('an open batch with no target collections', () => {
  it('names the empty list and offers to create the first collection', async () => {
    mocks.app = makeApp({ batch: BATCH })
    const empty = mountTable().get('.datatable .empty-state')

    expect(empty.get('.title').text()).toBe('No target collections yet')

    await empty.get('button').trigger('click')
    expect(mocks.menu.dialog.op).toBe('create')
  })

  // The first opening of a batch starts with [] while its collections load:
  // that is not "none yet".
  it('says nothing while the list loads', async () => {
    mocks.app = makeApp({ batch: BATCH })
    mocks.app.data.match.collection.pending = true
    const wrapper = mountTable()

    expect(wrapper.find('.datatable .empty-state').exists()).toBe(false)

    mocks.app.data.match.collection.pending = false
    await wrapper.vm.$nextTick()
    expect(wrapper.get('.datatable .empty-state .title').text()).toBe('No target collections yet')
  })
})

describe('the Create target collection button', () => {
  it('shows its label while there is nothing to list', () => {
    mocks.app = makeApp()
    const button = createButton(mountTable())

    expect(button.classes()).not.toContain('hiddenlabel')
    expect(button.find('.p-button-label').text()).toBe('Create target collection')
  })

  it('shows its label above an open batch with no collections yet', () => {
    mocks.app = makeApp({ batch: BATCH })

    expect(createButton(mountTable()).classes()).not.toContain('hiddenlabel')
  })

  it('is icon-only beside a list with rows', () => {
    mocks.app = makeApp({ batch: BATCH, collections: [COLLECTION] })

    expect(createButton(mountTable()).classes()).toContain('hiddenlabel')
  })

  // The tooltip repeats the label, so it is bound only while the label is
  // hidden; PrimeVue's directive marks an element it is bound to.
  it('is explained in a tooltip only while icon-only', () => {
    mocks.app = makeApp()
    expect(createButton(mountTable()).attributes('data-pd-tooltip')).toBeUndefined()

    mocks.app = makeApp({ batch: BATCH, collections: [COLLECTION] })
    expect(createButton(mountTable()).attributes('data-pd-tooltip')).toBe('true')
  })

  it('is named for a screen reader in both states', () => {
    mocks.app = makeApp()
    expect(createButton(mountTable()).attributes('aria-label')).toBe('Create target collection')

    mocks.app = makeApp({ batch: BATCH, collections: [COLLECTION] })
    expect(createButton(mountTable()).attributes('aria-label')).toBe('Create target collection')
  })
})

// The virtual scroller slices rows by a fixed height, which the density moves.
describe('the row height', () => {
  it("asks the density for the virtual scroller's row height", () => {
    mocks.app = makeApp({ batch: BATCH })
    mountTable()
    expect(mocks.app.ui.density.rowHeight).toHaveBeenCalledWith(35.74)
  })
})

// A collection's match tag names its peak intensity in the unit the backend
// serves on the row of the sample the match belongs to: with no sample focused
// that is the batch's best match, from any of its samples.
describe('the match tooltip', () => {
  const Row = {
    props: ['row'],
    setup(props, { slots }) {
      provide('row', props.row)
      return () => h('div', { class: 'row', id: props.row.target_collection_id }, slots.default?.())
    }
  }
  const mountRows = (collections, samples) => {
    mocks.app = makeApp({ batch: BATCH, collections })
    mocks.app.data.sample.list = samples
    return mount(MatchCollectionTable, {
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: Tooltip },
        stubs: {
          DataTable: {
            props: ['value'],
            components: { Row },
            template:
              '<div><Row v-for="r in value" :key="r.target_collection_id" :row="r"><slot /></Row></div>'
          },
          Column: {
            setup(_, { slots }) {
              const row = inject('row')
              return () => h('div', slots.body?.({ data: row }))
            }
          }
        }
      }
    })
  }
  const matched = (id, sampleItemId) => ({
    ...COLLECTION,
    target_collection_id: id,
    match: { sample_item_id: sampleItemId, match_score: 0.9, sample_peak_intensity_sum: 5600 }
  })
  const tip = (wrapper, id) => wrapper.find(`#${id} .match-tag`).attributes('data-tip')

  it("names the peak intensity in its match's sample's unit", () => {
    const wrapper = mountRows(
      [matched('tc-o', 's-o'), matched('tc-t', 's-t')],
      [
        { sample_item_id: 's-o', intensity_units: { intensity: 'counts' } },
        { sample_item_id: 's-t', intensity_units: { intensity: 'ions/s·ns' } }
      ]
    )
    expect(tip(wrapper, 'tc-o')).toMatch(/^Peak intensity: .+ counts$/)
    expect(tip(wrapper, 'tc-t')).toMatch(/^Peak intensity: .+ ions\/s·ns$/)
  })

  it('names no unit for a sample served none', () => {
    const wrapper = mountRows([matched('tc-n', 's-n')], [{ sample_item_id: 's-n' }])
    expect(tip(wrapper, 'tc-n')).toMatch(/^Peak intensity: [^ ]+$/)
  })
})

describe("a collection row's menu from the keyboard", () => {
  beforeEach(() => {
    mocks.app = makeApp({ batch: BATCH, collections: [COLLECTION] })
  })
  const table = (wrapper) => wrapper.findComponent({ name: 'DataTable' })

  it('keeps the menu keys from the row, which would cancel them', () => {
    expect(keysReachingRow(table(mountTable()).element)).toEqual(['F10', 'ArrowDown'])
  })

  it('opens under the row', async () => {
    const wrapper = mountTable()
    const row = document.createElement('tr')
    row.getBoundingClientRect = () => ({ left: 10, bottom: 80 })
    const originalEvent = new MouseEvent('contextmenu', { clientY: 900, cancelable: true })
    row.dispatchEvent(originalEvent)
    await table(wrapper).vm.$emit('rowContextmenu', { data: COLLECTION, originalEvent })

    const [[opened]] = mocks.menu.onClick.mock.calls
    expect(opened.data).toEqual(COLLECTION)
    expect(opened.originalEvent.clientY).toBe(80)
  })
})

// The batch chart's prompt asks for a collection, and its button brings the
// user here (stores/collectionTable.js). The table is PrimeVue's own, whose
// row attributes the pane looks its first row up by.
describe('asked for from the batch chart', () => {
  let wrapper
  const mountReal = (collections) => {
    mocks.app = makeApp({ batch: BATCH, collections })
    wrapper = mount(MatchCollectionTable, {
      attachTo: document.body,
      global: {
        plugins: [PrimeVue],
        directives: { tooltip: Tooltip },
        // The virtual scroller draws no row without a layout; its slot's
        // props are what the table body needs to draw them all.
        stubs: {
          VirtualScroller: {
            props: ['items'],
            methods: { scrollToIndex: () => {} },
            template: `<div><slot name="content" :items="items" :rows="items" :columns="$attrs.columns"
              :getItemOptions="(index) => ({ index })" :styleClass="''" :contentRef="() => {}"
              :spacerStyle="{}" :contentStyle="{}" /></div>`
          }
        }
      }
    })
  }

  beforeEach(() => vi.useFakeTimers())
  afterEach(() => {
    wrapper.unmount()
    vi.useRealTimers()
  })

  it('gives the focus to the first collection, and again when asked again', async () => {
    mountReal([COLLECTION, { ...COLLECTION, target_collection_id: 'tc-2' }])
    await nextTick()
    const row = wrapper.get('tbody tr').element

    useCollectionTable().focusTable()
    await nextTick()
    expect(document.activeElement).toBe(row)

    row.blur()
    useCollectionTable().focusTable()
    await nextTick()
    expect(document.activeElement).toBe(row)
  })

  it('gives the focus to the button that creates the first one where there is none', async () => {
    mountReal([])
    await nextTick()

    useCollectionTable().focusTable()
    await nextTick()
    expect(document.activeElement).toBe(wrapper.get('.empty-state button').element)
  })

  it('flashes once', async () => {
    mountReal([COLLECTION])
    useCollectionTable().focusTable()
    await nextTick()
    expect(wrapper.get('.panel').classes()).toContain('tab-moved')

    vi.advanceTimersByTime(1500)
    await nextTick()
    expect(wrapper.get('.panel').classes()).not.toContain('tab-moved')
  })
})
