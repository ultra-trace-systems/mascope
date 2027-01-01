import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { inject, nextTick, provide, reactive, toRef } from 'vue'
import PrimeVue from 'primevue/config'

// The *Find samples* destination (docs/dev/sample_filters_and_metadata.md,
// section 4.2): the values with their counts, the chips, the time strip, the
// count, the samples, and the two actions. The store is a stub with its real
// actions spied on, so what each control asks for is what is under test.

const mocks = vi.hoisted(() => ({ app: null, clipboard: null, location: null, notices: null }))

vi.mock('@/api', () => ({ api: { http: {} } }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/location', () => ({ useLocation: () => mocks.location }))
vi.mock('@/lib/dialogs', () => ({
  DialogBatchFromFilter: {
    name: 'DialogBatchFromFilter',
    props: ['visible'],
    emits: ['update:visible', 'created'],
    template: '<div />'
  },
  DialogBatchAddFiltered: {
    name: 'DialogBatchAddFiltered',
    props: ['visible', 'batch'],
    emits: ['update:visible', 'added'],
    template: '<div />'
  }
}))
vi.mock('@/lib/panes/PaneBrowserSample/stores/clipboard.js', () => ({
  useClipboard: () => mocks.clipboard
}))
vi.mock('@/lib/panes/SampleCountCell.vue', () => ({
  default: {
    name: 'SampleCountCell',
    props: ['file'],
    template: '<i>{{ file.sample_item_count }}</i>'
  }
}))
vi.mock('@/lib/base', async () => ({
  BaseCopyableField: { props: ['field'], template: '<span>{{ field }}</span>' },
  BaseEmptyState: (await import('@/lib/base/BaseEmptyState.vue')).default,
  BaseLoadError: (await import('@/lib/base/BaseLoadError.vue')).default
}))

import PaneFindSamples from '@/lib/panes/PaneFindSamples/PaneFindSamples.vue'

const SAMPLE = {
  sample_item_id: 's1',
  sample_item_name: 'Night 1',
  instrument: 'Orbi A',
  datetime_utc: '2026-01-05T10:00:00+00:00',
  polarity: '-',
  ionization_mode_name: 'Bromide',
  mz_min: 82.04,
  mz_max: 750,
  method_file: 'C:\\Methods\\neg.meth',
  filename: 'night_1.raw',
  sample_file_id: 'f1',
  sample_item_count: 3
}
const FACETS = {
  datetime_utc: [
    { value: '2026-01', count: 40 },
    { value: '2026-02', count: 2 }
  ],
  instrument: [{ value: 'orbi a', count: 42, label: 'Orbi A' }],
  chemistry: [],
  polarity: [{ value: '-', count: 42 }],
  mz_range: [{ value: [80, 750], count: 42 }],
  instrument_type: [],
  method: [],
  ms2: []
}

const LAB = { workspace_id: 'w1', is_system: false, my_role: 'editor' }
const BATCH = {
  sample_batch_id: 'b1',
  sample_batch_name: 'Night',
  sample_batch_type: 'ANALYSIS',
  dataset_id: 'd1',
  locked: 0
}

const makeApp = () =>
  reactive({
    auth: { user: { role_id: 200, is_superuser: false } },
    data: {
      finder: {
        filter: { v: 1 },
        filtered: false,
        list: [SAMPLE],
        selected: [],
        first: 0,
        rows: 100,
        total: 42,
        sortField: 'datetime_utc',
        sortOrder: -1,
        loaded: true,
        pending: false,
        loadError: null,
        facets: FACETS,
        facetsError: null,
        setWatching: vi.fn(),
        toggle: vi.fn(),
        setRange: vi.fn(),
        setFilter: vi.fn(),
        clear: vi.fn(),
        load: vi.fn(),
        refresh: vi.fn(),
        setPage: vi.fn(),
        setSort: vi.fn()
      },
      workspace: { list: [LAB], focused: LAB },
      batch: { focused: BATCH },
      instrument: { list: [] },
      ionization: { mode: { list: [] } }
    },
    ui: {
      density: { rowHeight: (px) => px },
      destination: { home: vi.fn() },
      help: { directive: () => ({}), docUrl: (path) => path },
      notification: {
        push: vi.fn(),
        on: (type, callback) => mocks.notices.set(type, callback)
      }
    }
  })

// A table that lays its rows out through the columns' own cells, as
// PrimeVue's does, without the virtual scroller, which draws none here.
const DataTable = {
  name: 'DataTable',
  props: ['value', 'selection', 'first', 'rows', 'totalRecords', 'sortField', 'sortOrder', 'lazy'],
  emits: ['update:selection', 'page', 'sort'],
  setup: (props) => provide('rows', toRef(props, 'value')),
  template: '<div class="datatable"><slot /></div>'
}
const Column = {
  name: 'Column',
  props: { header: null, field: null, sortable: { type: Boolean, default: false } },
  setup: () => ({ rows: inject('rows') }),
  template: `<div class="column" :data-header="header">
    <p v-for="row in rows"><slot name="body" :data="row">{{ row[field] }}</slot></p>
  </div>`
}
const DatePicker = {
  name: 'DatePicker',
  props: ['modelValue', 'inputId'],
  emits: ['update:modelValue'],
  template: '<input />'
}

let tips
const mountPane = () => {
  tips = new Map()
  const tooltip = (el, { value }) => tips.set(el, value)
  return mount(PaneFindSamples, {
    global: {
      plugins: [PrimeVue],
      stubs: { DataTable, Column, DatePicker },
      directives: { tooltip, help: {} }
    }
  })
}
const finder = () => mocks.app.data.finder
const button = (wrapper, label) => wrapper.findAll('button').find((b) => b.text() === label)
const cell = (wrapper, header) => wrapper.find(`[data-header="${header}"]`).text()
const picker = (wrapper, id) =>
  wrapper.findAllComponents(DatePicker).find((p) => p.props('inputId') === id)
// Why a button is off: its tooltip and its description say the same.
const reasonOf = (wrapper, label) => {
  const el = button(wrapper, label).element
  const said = el.getAttribute('aria-describedby')
  const reason = said ? wrapper.find(`[id="${said}"]`).text() : ''
  expect(tips.get(el.parentElement)).toBe(reason)
  expect(el.disabled).toBe(Boolean(reason))
  return reason
}
const CREATE = 'Create batch from this filter'
const ADD = 'Add to the open batch'

beforeEach(() => {
  vi.clearAllMocks()
  mocks.notices = new Map()
  mocks.app = makeApp()
  mocks.clipboard = { copy: vi.fn(() => Promise.resolve()) }
  mocks.location = { open: vi.fn() }
})

describe('the pane', () => {
  it('has the store look while it is on screen, and no longer', () => {
    const wrapper = mountPane()
    expect(finder().setWatching.mock.calls).toEqual([[true]])
    wrapper.unmount()
    expect(finder().setWatching.mock.calls).toEqual([[true], [false]])
  })

  it('always says how many samples the filter finds', async () => {
    const count = (wrapper) => wrapper.find('[data-testid="finder-count"]').text()
    const wrapper = mountPane()
    expect(count(wrapper)).toBe('42 samples')

    finder().total = 0
    await nextTick()
    expect(count(wrapper)).toBe('0 samples')

    finder().loaded = false
    await nextTick()
    expect(count(wrapper)).toBe('Counting')
  })
})

describe('the values', () => {
  it('are listed by clause with their counts, the clauses with none left out', () => {
    const wrapper = mountPane()
    const groups = wrapper.findAll('section.facet')
    expect(groups.map((g) => g.attributes('data-testid'))).toEqual([
      'facet-instrument',
      'facet-polarity',
      'facet-mz_range'
    ])
    expect(groups[0].text()).toContain('Orbi A')
    expect(groups[0].find('.count').text()).toBe('42')
  })

  it('narrow the filter by a click, and show as chosen', async () => {
    const wrapper = mountPane()
    const range = () => wrapper.find('[data-testid="facet-mz_range"] button.value')
    await range().trigger('click')
    expect(finder().toggle).toHaveBeenCalledWith('mz_range', [80, 750])

    finder().filter = { v: 1, mz_range: { rounded: [80, 750] } }
    await nextTick()
    expect(range().attributes('aria-pressed')).toBe('true')
  })

  it('keep a chosen one no sample has in view', async () => {
    const wrapper = mountPane()
    finder().filter = { v: 1, method: ['gone.meth'] }
    await nextTick()
    const method = wrapper.find('[data-testid="facet-method"]')
    expect(method.find('.name').text()).toBe('gone.meth')
    expect(method.find('.count').text()).toBe('0')
  })

  it('say when they could not be counted, with a retry of both answers', async () => {
    finder().facetsError = {}
    const wrapper = mountPane()
    expect(wrapper.find('.facets').text()).toContain('Could not count the values.')
    await button(wrapper, 'Try again').trigger('click')
    expect(finder().refresh).toHaveBeenCalledTimes(1)
  })
})

describe('the chips', () => {
  it('say there is no filter, or take a value out, or all of it', async () => {
    const wrapper = mountPane()
    expect(wrapper.find('.no-filter').text()).toBe('No filter: every sample you can see')
    expect(button(wrapper, 'Clear the filter')).toBeUndefined()

    finder().filter = { v: 1, instrument: ['orbi a'] }
    finder().filtered = true
    await nextTick()
    expect(wrapper.find('.no-filter').exists()).toBe(false)
    await wrapper.find('button[aria-label="Remove Instrument: Orbi A"]').trigger('click')
    expect(finder().setFilter).toHaveBeenCalledWith({ v: 1 })

    await button(wrapper, 'Clear the filter').trigger('click')
    expect(finder().clear).toHaveBeenCalledTimes(1)
  })
})

describe('the time', () => {
  const strip = (wrapper) => wrapper.findComponent({ name: 'CoverageStrip' })

  it('draws the months counted, and sets the days a drag covers', async () => {
    const wrapper = mountPane()
    expect(
      strip(wrapper)
        .props('bars')
        .map((bar) => [bar.id, bar.count])
    ).toEqual([
      ['2026-01', 40],
      ['2026-02', 2]
    ])
    expect(strip(wrapper).props('window')).toBeNull()

    strip(wrapper).vm.$emit('brush', { t0: '2026-01-05T06:00:00Z', t1: '2026-01-07T06:00:00Z' })
    expect(finder().setRange).toHaveBeenCalledWith({
      from: '2026-01-05T00:00:00Z',
      to: '2026-01-08T00:00:00Z'
    })
  })

  it('draws the range in force, an open end as far as the samples go', async () => {
    const wrapper = mountPane()
    const shown = async (datetime_utc) => {
      finder().filter = { v: 1, datetime_utc }
      await nextTick()
      return strip(wrapper).props('window')
    }

    expect(await shown({ from: '2026-01-05T00:00:00Z', to: '2026-01-08T00:00:00Z' })).toEqual({
      t0: '2026-01-05T00:00:00Z',
      t1: '2026-01-08T00:00:00Z'
    })
    expect(await shown({ from: '2026-01-05T00:00:00Z' })).toEqual({
      t0: '2026-01-05T00:00:00Z',
      t1: '2026-03-01T00:00:00Z'
    })
    expect(await shown({ to: '2026-01-08T00:00:00Z' })).toEqual({
      t0: '2026-01-01T00:00:00Z',
      t1: '2026-01-08T00:00:00Z'
    })
  })

  it('draws no range with no month to draw it over', async () => {
    finder().filter = { v: 1, datetime_utc: { from: '2026-01-05T00:00:00Z' } }
    finder().facets = { ...FACETS, datetime_utc: [] }
    expect(strip(mountPane()).props('window')).toBeNull()
  })

  // The pickers work in this browser's days, the filter in UTC ones.
  it('shows the first and the last day, and takes others', async () => {
    finder().filter = {
      v: 1,
      datetime_utc: { from: '2026-01-05T00:00:00Z', to: '2026-01-08T00:00:00Z' }
    }
    const wrapper = mountPane()
    const first = picker(wrapper, 'finder-from')
    const last = picker(wrapper, 'finder-to')
    expect(first.props('modelValue')).toEqual(new Date(2026, 0, 5))
    expect(last.props('modelValue')).toEqual(new Date(2026, 0, 7))

    first.vm.$emit('update:modelValue', new Date(2026, 0, 6))
    expect(finder().setRange).toHaveBeenLastCalledWith({
      from: '2026-01-06T00:00:00Z',
      to: '2026-01-08T00:00:00Z'
    })
    last.vm.$emit('update:modelValue', new Date(2026, 0, 10))
    expect(finder().setRange).toHaveBeenLastCalledWith({
      from: '2026-01-05T00:00:00Z',
      to: '2026-01-11T00:00:00Z'
    })
  })

  it('takes the other end along when one is moved past it, to one day', () => {
    finder().filter = {
      v: 1,
      datetime_utc: { from: '2026-01-05T00:00:00Z', to: '2026-01-08T00:00:00Z' }
    }
    const wrapper = mountPane()
    picker(wrapper, 'finder-from').vm.$emit('update:modelValue', new Date(2026, 0, 20))
    expect(finder().setRange).toHaveBeenLastCalledWith({
      from: '2026-01-20T00:00:00Z',
      to: '2026-01-21T00:00:00Z'
    })
    picker(wrapper, 'finder-to').vm.$emit('update:modelValue', new Date(2026, 0, 2))
    expect(finder().setRange).toHaveBeenLastCalledWith({
      from: '2026-01-02T00:00:00Z',
      to: '2026-01-03T00:00:00Z'
    })
  })

  it('opens an end that is cleared, and waits while a date is being typed', () => {
    finder().filter = {
      v: 1,
      datetime_utc: { from: '2026-01-05T00:00:00Z', to: '2026-01-08T00:00:00Z' }
    }
    const wrapper = mountPane()
    const first = picker(wrapper, 'finder-from')
    const last = picker(wrapper, 'finder-to')
    for (const typed of ['2026-0', new Date(NaN)]) {
      first.vm.$emit('update:modelValue', typed)
      last.vm.$emit('update:modelValue', typed)
    }
    expect(finder().setRange).not.toHaveBeenCalled()

    first.vm.$emit('update:modelValue', null)
    expect(finder().setRange).toHaveBeenLastCalledWith({ to: '2026-01-08T00:00:00Z' })
    last.vm.$emit('update:modelValue', null)
    expect(finder().setRange).toHaveBeenLastCalledWith({ from: '2026-01-05T00:00:00Z' })
  })
})

describe('the samples', () => {
  it('are listed with what the filter is made of, and the samples of each file', () => {
    const wrapper = mountPane()
    expect(
      wrapper.findAllComponents(Column).map((c) => [c.props('header'), c.props('sortable')])
    ).toEqual([
      [undefined, false],
      ['Sample', true],
      ['Datetime (UTC)', true],
      ['Instrument', true],
      ['Ionization mode', false],
      ['Polarity', true],
      ['m/z range', true],
      ['Samples', false],
      ['Method', false],
      ['Filename', true]
    ])
    expect(cell(wrapper, 'Sample')).toBe('Night 1')
    expect(cell(wrapper, 'Datetime (UTC)')).toBe('2026-01-05 10:00:00')
    expect(cell(wrapper, 'm/z range')).toBe('82 to 750')
    expect(cell(wrapper, 'Method')).toBe('neg.meth')
    expect(cell(wrapper, 'Samples')).toBe('3')
  })

  it('leave a cell empty where the sample has no m/z range or method', () => {
    finder().list = [{ ...SAMPLE, mz_min: null, method_file: null }]
    const wrapper = mountPane()
    expect(cell(wrapper, 'm/z range')).toBe('')
    expect(cell(wrapper, 'Method')).toBe('')
  })

  it('are paged and sorted by the server', async () => {
    const wrapper = mountPane()
    const table = wrapper.findComponent(DataTable)
    expect(table.props()).toMatchObject({ first: 0, rows: 100, totalRecords: 42, lazy: '' })

    table.vm.$emit('page', { first: 100, rows: 100 })
    table.vm.$emit('sort', { sortField: 'instrument', sortOrder: 1 })
    expect(finder().setPage).toHaveBeenCalledWith({ first: 100, rows: 100 })
    expect(finder().setSort).toHaveBeenCalledWith({ sortField: 'instrument', sortOrder: 1 })
  })

  it('go onto the clipboard when ticked, for a batch to take', async () => {
    const wrapper = mountPane()
    expect(wrapper.text()).not.toContain('selected')

    wrapper.findComponent(DataTable).vm.$emit('update:selection', [SAMPLE])
    await nextTick()
    await button(wrapper, 'Copy 1 selected').trigger('click')
    await nextTick()

    expect(mocks.clipboard.copy).toHaveBeenCalledWith([SAMPLE])
    expect(mocks.app.ui.notification.push).toHaveBeenCalledWith({
      type: 'copy_found_samples',
      status: 'info',
      message: '1 sample copied. Right-click a batch to paste them into it.'
    })
  })

  it('give way to what is missing: an answer, a match, a sample, the server', async () => {
    const wrapper = mountPane()
    const shows = (text) => wrapper.find('.table').text().includes(text)
    const table = () => wrapper.findComponent(DataTable).exists()

    finder().loaded = false
    await nextTick()
    expect(table()).toBe(false)
    expect(wrapper.find('[aria-label="Finding samples"]').exists()).toBe(true)

    Object.assign(finder(), { loaded: true, total: 0 })
    await nextTick()
    expect(shows('No acquisition samples yet')).toBe(true)

    finder().filtered = true
    await nextTick()
    expect(shows('No samples match')).toBe(true)
    const clear = wrapper.find('.table').findAll('button')[0]
    await clear.trigger('click')
    expect(finder().clear).toHaveBeenCalledTimes(1)

    finder().loadError = {}
    await nextTick()
    expect(shows('Could not find samples.')).toBe(true)
    await button(wrapper, 'Try again').trigger('click')
    expect(finder().refresh).toHaveBeenCalledTimes(1)
    // A retry under way takes the error off.
    finder().pending = true
    await nextTick()
    expect(shows('Could not find samples.')).toBe(false)
  })

  it('are read again, unasked, once a batch has been filled from a filter', () => {
    mountPane()
    const tell = mocks.notices.get('append_from_recipe')
    tell({ status: 'error' })
    expect(finder().load).not.toHaveBeenCalled()
    tell({ status: 'success' })
    expect(finder().load).toHaveBeenCalledWith({ background: true })
  })
})

describe('the two actions', () => {
  it('open their dialogs, the open batch with the second', async () => {
    const wrapper = mountPane()
    const create = wrapper.findComponent({ name: 'DialogBatchFromFilter' })
    const add = wrapper.findComponent({ name: 'DialogBatchAddFiltered' })
    expect(reasonOf(wrapper, CREATE)).toBe('')
    expect(reasonOf(wrapper, ADD)).toBe('')
    expect([create.props('visible'), add.props('visible')]).toEqual([false, false])

    await button(wrapper, CREATE).trigger('click')
    expect(create.props('visible')).toBe(true)
    await button(wrapper, ADD).trigger('click')
    expect(add.props('visible')).toBe(true)
    expect(add.props('batch')).toEqual(BATCH)
  })

  it('wait for a count, and need one that is not 0', async () => {
    const wrapper = mountPane()
    const both = async (change) => {
      Object.assign(finder(), { pending: false, loadError: null, total: 42, ...change })
      await nextTick()
      const reason = reasonOf(wrapper, CREATE)
      expect(reasonOf(wrapper, ADD)).toBe(reason)
      return reason
    }
    expect(await both({ pending: true })).toBe('Counting the samples')
    expect(await both({ total: 0 })).toBe('The filter finds no samples')
    expect(await both({ loadError: {} })).toBe('The samples could not be counted')
    expect(await both({})).toBe('')
  })

  it('need a workspace the person can edit to make a batch in, never an instrument', async () => {
    const wrapper = mountPane()
    const needed = 'You need a workspace you can edit to make a batch in'
    mocks.app.data.workspace.list = [{ ...LAB, my_role: 'guest' }]
    await nextTick()
    expect(reasonOf(wrapper, CREATE)).toBe(needed)
    mocks.app.data.workspace.list = [{ ...LAB, is_system: true }]
    await nextTick()
    expect(reasonOf(wrapper, CREATE)).toBe(needed)
  })

  it('need an open batch that can take samples', async () => {
    const wrapper = mountPane()
    const withBatch = async (batch, workspace = LAB) => {
      mocks.app.data.batch.focused = batch
      mocks.app.data.workspace.focused = workspace
      await nextTick()
      return reasonOf(wrapper, ADD)
    }
    expect(await withBatch(null)).toBe('Open a batch first, then come back here')
    expect(await withBatch({ ...BATCH, sample_batch_type: 'ACQUISITION' })).toBe(
      'The open batch is an acquisition batch, which only new raw files fill'
    )
    expect(await withBatch(BATCH, { ...LAB, my_role: 'guest' })).toBe(
      'You need the editor role in the workspace of the open batch'
    )
    expect(await withBatch({ ...BATCH, locked: 1 })).toBe('The open batch is locked')
  })

  it('say what came of them, with the way to the batch, until the filter changes', async () => {
    const wrapper = mountPane()
    const outcome = () => wrapper.find('[data-testid="finder-outcome"]')
    expect(outcome().exists()).toBe(false)

    wrapper
      .findComponent({ name: 'DialogBatchFromFilter' })
      .vm.$emit('created', { batch: BATCH, count: 42, workspace_id: 'w9' })
    await nextTick()
    expect(outcome().text()).toContain('Building "Night" with 42 samples.')
    await button(wrapper, 'Open the batch').trigger('click')
    expect(mocks.location.open).toHaveBeenCalledWith({
      workspace: 'w9',
      dataset: 'd1',
      batch: 'b1',
      tab: 'batch'
    })

    wrapper.findComponent({ name: 'DialogBatchAddFiltered' }).vm.$emit('added', BATCH)
    await nextTick()
    expect(outcome().text()).toContain('Adding the samples to "Night".')
    await button(wrapper, 'Open the batch').trigger('click')
    expect(mocks.app.ui.destination.home).toHaveBeenCalledTimes(1)

    finder().filter = { v: 1, polarity: ['-'] }
    await nextTick()
    expect(outcome().exists()).toBe(false)
  })
})
