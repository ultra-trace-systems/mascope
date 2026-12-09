import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import Tooltip from 'primevue/tooltip'
import DataTable from 'primevue/datatable'

// The store reaches into useApp() only for the focused dataset id, which forms
// the localStorage key, and the batch list; a stub keeps the rest of the app
// store graph out.
const { app } = vi.hoisted(() => ({ app: { current: null } }))
vi.mock('@/stores', () => ({ useApp: () => app.current }))

// What BatchTable needs besides this store, for the cases that mount it.
vi.mock('@/lib/base', () => ({
  BaseTabbedPanel: { props: ['label'], template: '<div><h1>{{ label }}</h1><slot /></div>' },
  BaseCopyableField: true,
  BaseStatusIcon: true,
  BaseEmptyState: true
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores', async () => ({
  ...(await import('@/lib/panes/PaneBrowserSample/stores/batchTableConfig')),
  useBatchContextMenu: () => ({ dialog: {}, selection: null }),
  useBatchStatus: () => ({ config: {} })
}))

import BatchTable from '@/lib/panes/PaneBrowserSample/BatchTable.vue'
import {
  BATCH_SEARCH_FIELDS,
  useBatchTableConfig
} from '@/lib/panes/PaneBrowserSample/stores/batchTableConfig'

const KEY = 'sample-browser-dataset[ds-1]'

let pinia = null

// A page load: a fresh pinia re-runs the store setup (and its restore), while
// localStorage survives. Disposing the previous one retires its watchers, the
// way closing the page would.
const load = () => {
  if (pinia) disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  return useBatchTableConfig()
}

// Only 'restores the default sort order after sorting back to it' is a
// regression test: it is the one case here that fails on the pre-fix store,
// where writeConfig skipped the write for a default config without clearing the
// stale entry an earlier non-default one had left behind (#1391). The other
// three are baseline coverage for a store that had no tests at all - they pass
// before and after the fix, and are here to pin behaviour the fix must not
// disturb.
describe('useBatchTableConfig persistence', () => {
  beforeEach(() => {
    localStorage.clear()
    app.current = reactive({ data: { dataset: { focusedId: 'ds-1' } } })
  })

  afterEach(() => {
    if (pinia) disposePinia(pinia)
    pinia = null
  })

  // No search term is ever set here: an ascending sort is on its own already
  // unequal to the default, so it is stored and restored without the filter
  // value the issue's workaround relied on. That held before the fix too -
  // this is the baseline the regression case below builds on.
  it('persists a non-default sort order with no search term set', async () => {
    const table = load()
    table.config.sortOrder = 1
    await nextTick()

    const reopened = load()
    expect(reopened.config.sortOrder).toBe(1)
    expect(reopened.config.filters.global.value).toBeNull()
  })

  // The #1391 regression test for batch sorting that would not stick - the only
  // case in this file that fails without the fix.
  it('restores the default sort order after sorting back to it', async () => {
    const table = load()
    table.config.sortOrder = 1 // ascending - stored
    await nextTick()

    const reopened = load()
    reopened.config.sortOrder = -1 // back to descending, no search term typed
    await nextTick()

    // Before the fix the stale ascending entry survived here and was restored.
    expect(localStorage.getItem(KEY)).toBeNull()
    expect(load().config.sortOrder).toBe(-1)
  })

  // A search term and a non-default sort travelling together - the shape the
  // issue's workaround produced, since a filter value on its own already keeps
  // the config unequal to the default.
  it('persists a search term alongside a non-default sort order', async () => {
    const table = load()
    table.config.filters.global.value = 'blank'
    table.config.sortOrder = 1
    await nextTick()

    const reopened = load()
    expect(reopened.config.sortOrder).toBe(1)
    expect(reopened.config.filters.global.value).toBe('blank')
  })

  it('keys the stored config by dataset', async () => {
    const table = load()
    table.config.sortOrder = 1
    await nextTick()

    app.current.data.dataset.focusedId = 'ds-2'
    await nextTick()
    expect(table.config.sortOrder).toBe(-1) // nothing stored for ds-2

    app.current.data.dataset.focusedId = 'ds-1'
    await nextTick()
    expect(table.config.sortOrder).toBe(1)
  })
})

// The list the previous/next batch arrows step through. The table is mounted
// only while no batch is focused, so the list may not depend on it.
describe('the rows the batch arrows step through', () => {
  const batch = (id, name, more = {}) => ({
    sample_batch_id: id,
    sample_batch_name: name,
    ...more
  })
  // Names a plain string order gets wrong (10 before 2), one only an
  // accent-blind search finds, one with no name, and one whose description
  // alone holds the search term: the table does not search descriptions.
  const BATCHES = [
    batch('b2', 'Résumé 2'),
    batch('b0', null),
    batch('b10', 'resume 10'),
    batch('b1', 'Resume 1'),
    batch('bx', 'Blank', { sample_batch_description: 'resume' })
  ]
  const ids = (rows) => rows.map((row) => row.sample_batch_id)

  const mountTable = () =>
    mount(BatchTable, {
      global: { plugins: [pinia, PrimeVue], directives: { tooltip: Tooltip } }
    })

  beforeEach(() => {
    localStorage.clear()
    app.current = reactive({
      data: {
        dataset: { focusedId: 'ds-1', focused: { dataset_name: 'Dataset 1' } },
        batch: { list: BATCHES, focused: null, pending: false, error: null }
      },
      ui: {
        density: { rowHeight: (px) => px },
        split: { top: 50 },
        help: { right: () => ({}), docUrl: () => '' }
      }
    })
  })

  afterEach(() => {
    if (pinia) disposePinia(pinia)
    pinia = null
  })

  it('come from the batch store, with no table mounted', () => {
    expect(ids(load().sortedFilteredBatchList)).toEqual(['b10', 'b2', 'b1', 'bx', 'b0'])
  })

  it('follow the list as it changes', () => {
    const table = load()
    expect(ids(table.sortedFilteredBatchList)).not.toContain('new')

    app.current.data.batch.list = [batch('new', 'Zero'), ...BATCHES.slice(0, 2)]
    expect(ids(table.sortedFilteredBatchList)).toEqual(['new', 'b2', 'b0'])
  })

  it('leave the order of the store list itself alone', () => {
    load().sortedFilteredBatchList
    expect(ids(app.current.data.batch.list)).toEqual(['b2', 'b0', 'b10', 'b1', 'bx'])
  })

  it('keep the order of the store list with no sort column', () => {
    const table = load()
    table.config.sortField = null
    expect(ids(table.sortedFilteredBatchList)).toEqual(['b2', 'b0', 'b10', 'b1', 'bx'])
  })

  it.each([
    ['no search, descending', null, 'contains', -1, ['b10', 'b2', 'b1', 'bx', 'b0']],
    ['no search, ascending', null, 'contains', 1, ['bx', 'b1', 'b2', 'b10', 'b0']],
    ['a search, descending', 'RESUME', 'contains', -1, ['b10', 'b2', 'b1']],
    ['a search, ascending', 'RESUME', 'contains', 1, ['b1', 'b2', 'b10']],
    ['a cleared search', '', 'contains', 1, ['bx', 'b1', 'b2', 'b10', 'b0']],
    ['another match mode', '1', 'endsWith', 1, ['b1']],
    ['a search that hides every row', 'nothing', 'contains', 1, []]
  ])('are the rows the table shows: %s', async (_, value, matchMode, sortOrder, expected) => {
    const table = load()
    const wrapper = mountTable()
    table.config.sortOrder = sortOrder
    table.config.filters.global = { value, matchMode }
    await nextTick()

    const shown = wrapper.findComponent(DataTable).vm.processedData
    expect(ids(shown)).toEqual(expected)
    expect(ids(table.sortedFilteredBatchList)).toEqual(expected)
    wrapper.unmount()
  })

  it('are searched by the fields the table is given', () => {
    load()
    const wrapper = mountTable()
    expect(wrapper.findComponent(DataTable).props('globalFilterFields')).toBe(BATCH_SEARCH_FIELDS)
    wrapper.unmount()
  })

  it('are counted in the header of the table while searching', async () => {
    const table = load()
    const wrapper = mountTable()
    table.config.filters.global.value = 'resume'
    await nextTick()
    await nextTick()
    expect(wrapper.get('h1').text()).toBe('Batches (3/5)')

    // An empty list runs no filter, so the table reports no count of its own.
    app.current.data.batch.list = []
    await nextTick()
    expect(wrapper.get('h1').text()).toBe('Batches (0/0)')
    wrapper.unmount()
  })
})
