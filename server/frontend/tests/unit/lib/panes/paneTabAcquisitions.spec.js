import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive, toRefs } from 'vue'

// Raw files lists the sample files of the instrument chosen in the toolbar, or
// of every instrument the user can see when none is. Two things are under test
// here: that a row says which instrument its file was filed under, and the
// handover between Choose chemistry and the ionization settings, which are
// both modal and so cannot be open at once.

const mocks = vi.hoisted(() => ({
  app: null,
  uppy: null,
  confirm: null,
  peakAssignment: false,
  sampleLinks: null
}))

vi.mock('@/api', () => ({
  api: {
    http: { get: vi.fn(), post: vi.fn() },
    socket: { on: vi.fn(), addSubscription: vi.fn(), removeSubscription: vi.fn() }
  }
}))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/runtime', () => ({ runtime: { meta: {}, config: {}, version: null } }))
// The pane reads the store's own filters through storeToRefs; the stub store
// is a plain reactive object, which toRefs unwraps the same way. The rest of
// pinia is left alone - other modules in the import graph define real stores.
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal()),
  storeToRefs: (store) => toRefs(store)
}))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => mocks.confirm }))
// A getter, so each test can switch peak assignment on or off.
vi.mock('@/lib/features', async (importOriginal) => ({
  ...(await importOriginal()),
  get peakAssignmentEnabled() {
    return mocks.peakAssignment
  }
}))
vi.mock('@uppy/vue', () => ({
  UppyContextProvider: { name: 'UppyContextProvider', template: '<div><slot /></div>' }
}))
vi.mock('@uppy/dashboard', () => ({ default: class Dashboard {} }))
vi.mock('@uppy/drop-target', () => ({ default: class DropTarget {} }))
// The store the Samples column and the picker share (lib/sampleLinks.js),
// reduced to the state the pane reads and the actions it calls.
vi.mock('@/lib/sampleLinks', async (importOriginal) => ({
  ...(await importOriginal()),
  useSampleLinks: () => mocks.sampleLinks
}))
vi.mock('@/lib/toolbars', () => ({
  InstrumentSelector: { name: 'InstrumentSelector', template: '<div />' }
}))

import PaneTabAcquisitions from '@/lib/panes/PaneTabAcquisitions.vue'
import BaseContextMenu from '@/lib/base/BaseContextMenu.vue'
import { keysReachingRow } from '../menuKeys'

const file = (id, instrument, status = 'needs_chemistry') => ({
  sample_file_id: id,
  filename: `${instrument}_${id}.raw`,
  instrument,
  polarity: '-',
  datetime: '2026-09-23 10:00:00',
  processing_status: status
})

// PrimeVue's pieces are reduced to passthroughs that keep their props
// readable and still render their slots.
const passthrough = (name) => ({
  name,
  props: {
    // Typed, so that the bare `sortable` attribute arrives as a boolean
    // rather than as the empty string an untyped prop would keep.
    sortable: { type: Boolean, default: false },
    modelValue: null,
    visible: null,
    action: null,
    label: null,
    header: null,
    field: null,
    options: null,
    disabled: null,
    value: null,
    files: null,
    groups: null,
    filename: null,
    resume: { type: Boolean, default: false },
    instrument: null,
    polarity: null,
    model: null
  },
  emits: [
    'update:modelValue',
    'update:visible',
    'update:action',
    'click',
    'configure',
    'submit',
    'open'
  ],
  // The empty slot the way DataTable renders it: only with nothing to list.
  template: '<div><slot /><slot v-if="!value?.length" name="empty" /><slot name="footer" /></div>'
})

const stubs = Object.fromEntries(
  [
    'Button',
    'Select',
    'Tag',
    'DatePicker',
    'DataTable',
    'Column',
    'IconField',
    'InputIcon',
    'InputText',
    'FloatLabel',
    'ContextMenu',
    'ProgressSpinner',
    'DialogSampleOp',
    'DialogBatchImport',
    'DialogFileUpload',
    'DialogIonizationOp',
    'DialogChooseChemistry',
    'DialogCalibrationTrend',
    'DialogOpenSamples'
  ].map((name) => [name, passthrough(name)])
)

function makeApp() {
  mocks.uppy = {
    use: vi.fn(function () {
      return this
    }),
    on: vi.fn(function () {
      return this
    }),
    getPlugin: vi.fn(() => null),
    removePlugin: vi.fn()
  }
  return reactive({
    data: {
      acquisition: {
        list: [file('a', 'Orbi-Lab1'), file('b', 'Tof-Lab2')],
        selected: [],
        focused: null,
        multiselected: false,
        search: '',
        searchQuery: '',
        polarity: '',
        first: 0,
        rows: 100,
        total: 2,
        sortField: 'datetime',
        sortOrder: -1,
        time: { mode: 'Last 24 hours', range: { min: null, max: null } },
        processingStatus: null,
        loaded: true,
        pending: false,
        loadError: null,
        load: vi.fn(),
        setSort: vi.fn(),
        setPage: vi.fn(),
        setTimeMode: vi.fn(),
        resetFilters: vi.fn(),
        // The store's: the box and the request emptied at once.
        clearSearch: vi.fn(function () {
          this.search = ''
          this.searchQuery = ''
        }),
        unfocus: vi.fn(),
        setWatching: vi.fn()
      },
      batch: { focused: { sample_batch_id: 'sb-1' } },
      instrument: {
        focused: null,
        list: [
          { instrument: 'Orbi-Lab1', type: 'orbi' },
          { instrument: 'Tof-Lab2', type: 'tof' }
        ],
        // The store's: the class its files recorded, by name.
        typeOf(name) {
          return this.list.find((i) => i.instrument === name)?.type ?? null
        }
      }
    },
    ui: { density: { rowHeight: vi.fn((px) => px) }, darkmode: { active: false } },
    uppy: {
      get: () => mocks.uppy,
      invalidFiles: [],
      addFromDialog: vi.fn()
    }
  })
}

const mountPane = (active = true) =>
  mount(PaneTabAcquisitions, { props: { active }, global: { stubs } })

const columns = (wrapper) => wrapper.findAllComponents({ name: 'Column' })
const chemistryDialog = (wrapper) => wrapper.findComponent({ name: 'DialogChooseChemistry' })
const ionizationDialog = (wrapper) => wrapper.findComponent({ name: 'DialogIonizationOp' })

describe('PaneTabAcquisitions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.app = makeApp()
    mocks.confirm = { require: vi.fn() }
    mocks.peakAssignment = false
    mocks.sampleLinks = reactive({
      picker: null,
      open: vi.fn(),
      closePicker: vi.fn(),
      openSamples: vi.fn(),
      isBusy: () => false
    })
  })

  // Raw files fills the main area, and the breadcrumb is what names it: a
  // heading over the list would say it a second time, right under it. The
  // filter row is the page's top.
  it('starts with its filter row, under no heading of its own', () => {
    const wrapper = mountPane()

    expect(wrapper.find('h1, h2, h3').exists()).toBe(false)
    expect(wrapper.find('.pane-wrapper > :first-child').classes()).toContain('acquisition-menu')
  })

  // A section with a name is a region a screen reader lists, as Recent's is.
  it('is a region named Raw files', () => {
    const page = mountPane().element

    expect(page.tagName).toBe('SECTION')
    expect(page.getAttribute('aria-label')).toBe('Raw files')
  })

  describe('the instrument column', () => {
    // With no instrument chosen in the toolbar the list spans every
    // instrument the user can see, and the file name need not begin with the
    // one it was filed under - an upload reports its instrument, and the
    // stored name keeps whatever the file was called.
    it('says which instrument each file was filed under, and leads with it', () => {
      const wrapper = mountPane()

      const [first] = columns(wrapper)
      expect(first.props('field')).toBe('instrument')
      expect(first.props('header')).toBe('Instrument')
      // Ahead of the file name: with every instrument listed at once it is
      // what the rows group by, and the name no longer begins with it.
      expect(columns(wrapper).map((c) => c.props('field'))).toEqual([
        'instrument',
        'filename',
        'processing_status',
        'sample_item_count',
        'polarity',
        'datetime'
      ])
    })

    // The list is paginated server-side, so sorting has to be one the API
    // accepts: `instrument` is a SampleFileSortColumn, and the store passes
    // the field through unmapped.
    it('sorts on it', () => {
      const wrapper = mountPane()

      const instrument = columns(wrapper).find((c) => c.props('field') === 'instrument')
      expect(instrument.props('sortable')).toBe(true)
    })
  })

  // A file's samples, counted per row; the count is the link to them
  // (docs/dev/raw_file_sample_links.md, section 4.3). The cell itself is
  // SampleCountCell, tested in its own spec.
  describe('the Samples column', () => {
    const samplesColumn = (wrapper) =>
      columns(wrapper).find((c) => c.props('field') === 'sample_item_count')

    it('comes after Status, headed Samples', () => {
      const wrapper = mountPane()

      const fields = columns(wrapper).map((c) => c.props('field'))
      expect(fields.indexOf('sample_item_count')).toBe(fields.indexOf('processing_status') + 1)
      expect(samplesColumn(wrapper).props('header')).toBe('Samples')
    })

    // The count is added to each page outside the query that sorts and
    // pages, so the server cannot sort on it.
    it('does not sort', () => {
      expect(samplesColumn(mountPane()).props('sortable')).toBe(false)
    })
  })

  describe('the picker of a file in several batches', () => {
    const picker = (wrapper) => wrapper.findComponent({ name: 'DialogOpenSamples' })
    const GROUPS = [{ sample_batch_id: 'b1', items: [] }]

    it('is shut until a count names several batches', () => {
      expect(picker(mountPane()).props('visible')).toBe(false)
    })

    it("shows the store's groups under the file's name", async () => {
      const wrapper = mountPane()
      mocks.sampleLinks.picker = { file: file('a', 'Orbi-Lab1'), groups: GROUPS }
      await wrapper.vm.$nextTick()

      expect(picker(wrapper).props('visible')).toBe(true)
      expect(picker(wrapper).props('groups')).toEqual(GROUPS)
      expect(picker(wrapper).props('filename')).toBe('Orbi-Lab1_a.raw')
    })

    it('goes where it says, through the store', async () => {
      mocks.sampleLinks.picker = { file: file('a', 'Orbi-Lab1'), groups: GROUPS }
      const wrapper = mountPane()

      await picker(wrapper).vm.$emit('open', { batch: 'b1' })

      expect(mocks.sampleLinks.open).toHaveBeenCalledWith({ batch: 'b1' })
    })

    it('is shut through the store', async () => {
      mocks.sampleLinks.picker = { file: file('a', 'Orbi-Lab1'), groups: GROUPS }
      const wrapper = mountPane()

      await picker(wrapper).vm.$emit('update:visible', false)

      expect(mocks.sampleLinks.closePicker).toHaveBeenCalled()
    })
  })

  describe('setting up a chemistry from Choose chemistry', () => {
    const openChemistry = async (wrapper) => {
      mocks.app.data.acquisition.selected = [file('a', 'Orbi-Lab1')]
      await chemistryDialog(wrapper).vm.$emit('update:visible', true)
      return wrapper
    }

    it('gives way to the ionization settings and comes back with them closed', async () => {
      const wrapper = await openChemistry(mountPane())

      await chemistryDialog(wrapper).vm.$emit('configure')
      expect(chemistryDialog(wrapper).props('visible')).toBe(false)
      expect(ionizationDialog(wrapper).props('visible')).toBe(true)

      await ionizationDialog(wrapper).vm.$emit('update:visible', false)
      expect(chemistryDialog(wrapper).props('visible')).toBe(true)
      // The same files, so the mode just added can be chosen for them.
      expect(chemistryDialog(wrapper).props('files')).toHaveLength(1)
    })

    // The toolbar opens the same settings, and closing them there must not
    // raise a dialog the user never asked for. Files are selected, so that
    // only having been asked can be what holds the dialog back.
    it('does not open it after the ionization settings were opened from the toolbar', async () => {
      const wrapper = mountPane()
      mocks.app.data.acquisition.selected = [file('a', 'Orbi-Lab1')]

      await ionizationDialog(wrapper).vm.$emit('update:visible', true)
      await ionizationDialog(wrapper).vm.$emit('update:visible', false)

      expect(chemistryDialog(wrapper).props('visible')).toBe(false)
    })

    // Between the two dialogs the files can be deleted, or the instrument
    // switched, either of which clears the selection.
    it('does not come back with nothing left to choose a chemistry for', async () => {
      const wrapper = await openChemistry(mountPane())
      await chemistryDialog(wrapper).vm.$emit('configure')

      mocks.app.data.acquisition.selected = []
      await ionizationDialog(wrapper).vm.$emit('update:visible', false)

      expect(chemistryDialog(wrapper).props('visible')).toBe(false)
    })
  })

  // The store holds a socket room per instrument shown and reloads on their
  // events. Raw files is one tab among several and the store outlives it, so
  // a tab parked elsewhere should pay none of that.
  describe('telling the store whether anyone is looking', () => {
    it('reports the tab it is on from the start', () => {
      mountPane(true)
      expect(mocks.app.data.acquisition.setWatching).toHaveBeenCalledWith(true)

      vi.clearAllMocks()
      mountPane(false)
      expect(mocks.app.data.acquisition.setWatching).toHaveBeenCalledWith(false)
    })

    it('reports leaving and returning', async () => {
      const wrapper = mountPane(true)

      await wrapper.setProps({ active: false })
      expect(mocks.app.data.acquisition.setWatching).toHaveBeenLastCalledWith(false)

      await wrapper.setProps({ active: true })
      expect(mocks.app.data.acquisition.setWatching).toHaveBeenLastCalledWith(true)
    })

    it('reports going away for good', () => {
      mountPane(true).unmount()

      expect(mocks.app.data.acquisition.setWatching).toHaveBeenLastCalledWith(false)
    })
  })

  describe('what Choose chemistry is asked about', () => {
    // A row is replaced in the list when its status changes; the selection
    // holds the copy taken when it was picked, which the dialog would
    // otherwise judge a stale status by.
    it('hands it the rows as the list has them now', () => {
      const chosen = file('a', 'Orbi-1', 'needs_chemistry')
      mocks.app.data.acquisition.selected = [chosen]
      mocks.app.data.acquisition.list = [{ ...chosen, processing_status: 'done' }]

      const wrapper = mountPane()

      expect(chemistryDialog(wrapper).props('files')[0].processing_status).toBe('done')
    })

    // Nothing stops the files being processed, or given a chemistry by
    // someone else, while the ionization settings are open.
    it('does not come back for files the server would now refuse', async () => {
      const chosen = file('a', 'Orbi-1', 'needs_chemistry')
      mocks.app.data.acquisition.selected = [chosen]
      mocks.app.data.acquisition.list = [chosen]
      const wrapper = mountPane()
      await chemistryDialog(wrapper).vm.$emit('update:visible', true)
      await chemistryDialog(wrapper).vm.$emit('configure')

      // Picked up for processing while the settings were open.
      mocks.app.data.acquisition.list = [
        {
          ...chosen,
          processing_status: 'converted',
          processing_updated_utc: new Date().toISOString()
        }
      ]
      await ionizationDialog(wrapper).vm.$emit('update:visible', false)

      expect(chemistryDialog(wrapper).props('visible')).toBe(false)
    })

    // Whether an open is the return from the settings is the pane's to say.
    // A visit that ends without one must leave nothing behind: the next open
    // is for whatever is selected by then, and starts empty.
    it('says an open is a resume only when it is the one it reopened', async () => {
      const chosen = file('a', 'Orbi-Lab1', 'needs_chemistry')
      mocks.app.data.acquisition.selected = [chosen]
      mocks.app.data.acquisition.list = [chosen]
      const wrapper = mountPane()
      await chemistryDialog(wrapper).vm.$emit('update:visible', true)
      expect(chemistryDialog(wrapper).props('resume')).toBe(false)

      await chemistryDialog(wrapper).vm.$emit('configure')
      await ionizationDialog(wrapper).vm.$emit('update:visible', false)
      expect(chemistryDialog(wrapper).props('resume')).toBe(true)

      // Processed, or cancelled - either way that dialog is done with.
      await chemistryDialog(wrapper).vm.$emit('update:visible', false)
      await chemistryDialog(wrapper).vm.$emit('update:visible', true)
      expect(chemistryDialog(wrapper).props('resume')).toBe(false)
    })

    it('says nothing about a resume when it decided not to come back', async () => {
      const chosen = file('a', 'Orbi-Lab1', 'needs_chemistry')
      mocks.app.data.acquisition.selected = [chosen]
      mocks.app.data.acquisition.list = [chosen]
      const wrapper = mountPane()
      await chemistryDialog(wrapper).vm.$emit('update:visible', true)
      await chemistryDialog(wrapper).vm.$emit('configure')

      // Taken up for processing while the settings were open, so no return.
      mocks.app.data.acquisition.list = [
        {
          ...chosen,
          processing_status: 'converted',
          processing_updated_utc: new Date().toISOString()
        }
      ]
      await ionizationDialog(wrapper).vm.$emit('update:visible', false)
      expect(chemistryDialog(wrapper).props('visible')).toBe(false)

      // Later, for different files that can be bound.
      mocks.app.data.acquisition.list = [chosen]
      await chemistryDialog(wrapper).vm.$emit('update:visible', true)

      expect(chemistryDialog(wrapper).props('resume')).toBe(false)
    })
  })

  // The list is narrowed to a time range, and on a server whose files are
  // older than the range it opened empty, saying only that no files matched
  // the filters. The empty state now names the range and offers the way out,
  // and All time is a range the selector offers at all.
  describe('an empty list', () => {
    const buttons = (wrapper) => wrapper.findAllComponents({ name: 'Button' })
    const button = (wrapper, label) => buttons(wrapper).find((b) => b.props('label') === label)
    const labels = (wrapper) =>
      buttons(wrapper)
        .map((b) => b.props('label'))
        .filter((label) => label?.startsWith('Show') || label === 'Clear filters')
    // The stub passes `inputId` through to its root, where the DOM keeps it
    // lowercased.
    const timeSelect = (wrapper) =>
      wrapper.findAllComponents({ name: 'Select' }).find((s) => s.attributes('inputid') === 'time')
    // v-show hides the table through its inline style; the stub keeps its
    // own empty-slot text in the DOM either way, so the explanation under the
    // table is read off its own element.
    const tableHidden = (wrapper) =>
      (wrapper.findComponent({ name: 'DataTable' }).attributes('style') ?? '').includes(
        'display: none'
      )
    const explanation = (wrapper) => wrapper.find('.empty-list').text()

    it('offers All time among the ranges', () => {
      const wrapper = mountPane()

      expect(timeSelect(wrapper).props('options')).toEqual([
        'Last 24 hours',
        'Last 7 days',
        'Last 30 days',
        'Last 90 days',
        'All time'
      ])
    })

    it('names the range in force and offers the next one up, or all time', () => {
      mocks.app.data.acquisition.list = []
      const wrapper = mountPane()

      expect(wrapper.text()).toContain('No raw files in the last 24 hours')
      expect(labels(wrapper)).toEqual(['Show last 7 days', 'Show all time'])
      expect(tableHidden(wrapper)).toBe(true)
    })

    // The selector goes through the store as the empty list does, so the two
    // leave the same state behind: a date range's ends are dropped either way.
    it('routes the selector through the store', async () => {
      const wrapper = mountPane()

      await timeSelect(wrapper).vm.$emit('update:modelValue', 'Last 30 days')

      expect(mocks.app.data.acquisition.setTimeMode).toHaveBeenCalledWith('Last 30 days')
    })

    it('widens the range in one click', async () => {
      mocks.app.data.acquisition.list = []
      const wrapper = mountPane()

      await button(wrapper, 'Show last 7 days').vm.$emit('click')
      expect(mocks.app.data.acquisition.setTimeMode).toHaveBeenLastCalledWith('Last 7 days')

      await button(wrapper, 'Show all time').vm.$emit('click')
      expect(mocks.app.data.acquisition.setTimeMode).toHaveBeenLastCalledWith('All time')
    })

    it('follows the range as it widens', async () => {
      mocks.app.data.acquisition.list = []
      const wrapper = mountPane()

      mocks.app.data.acquisition.time.mode = 'Last 90 days'
      await wrapper.vm.$nextTick()

      expect(wrapper.text()).toContain('No raw files in the last 90 days')
      expect(labels(wrapper)).toEqual(['Show all time'])
    })

    // A date range has no next preset; all time is its one step out.
    it('offers all time alone from an explicit date range', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'range'
      const wrapper = mountPane()

      expect(wrapper.text()).toContain('No raw files in the selected date range')
      expect(labels(wrapper)).toEqual(['Show all time'])
    })

    it('has nothing to widen to from all time', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      const wrapper = mountPane()

      expect(wrapper.text()).toContain('No raw files yet')
      expect(labels(wrapper)).toEqual([])
    })

    it('names the instrument when one is chosen and has no files at all', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      mocks.app.data.instrument.focused = { instrument: 'Orbi-Lab1' }
      const wrapper = mountPane()

      expect(wrapper.text()).toContain('No raw files from this instrument')
    })

    // With all time in force and no status filter nothing narrowed the query:
    // the way out is getting files in, so the import guide is linked.
    const guideLink = (wrapper) => button(wrapper, 'How to import raw files')

    it('links the import guide when the server has no files at all', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      const wrapper = mountPane()

      const link = guideLink(wrapper)
      expect(link).toBeTruthy()
      expect(link.attributes('href')).toBe('/docs/guides/import-files/#get-the-raw-files-in')
      expect(link.attributes('target')).toBe('_blank')
    })

    it('links the import guide when the chosen instrument has no files', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      mocks.app.data.instrument.focused = { instrument: 'Orbi-Lab1' }
      const wrapper = mountPane()

      expect(guideLink(wrapper)).toBeTruthy()
    })

    // Under a narrower range, or a status filter, the files may be there:
    // widening or clearing is the way out, not importing.
    it('does not link the import guide while a range is in force', () => {
      mocks.app.data.acquisition.list = []
      const wrapper = mountPane()

      expect(guideLink(wrapper)).toBeUndefined()
    })

    it('does not link the import guide while a status filter narrows all time', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      mocks.app.data.acquisition.processingStatus = ['failed']
      const wrapper = mountPane()

      expect(guideLink(wrapper)).toBeUndefined()
      expect(labels(wrapper)).toEqual(['Clear filters'])
    })

    it('does not link the import guide when files are listed', () => {
      mocks.app.data.acquisition.time.mode = 'All time'
      const wrapper = mountPane()

      expect(guideLink(wrapper)).toBeUndefined()
    })

    // The polarity filter narrows only the page on screen: files were found,
    // and the match may be on another page. So the table stays up, paginator
    // included, with the message in its body, and nothing is said about the
    // range, which is not what hid them.
    it('keeps the table up when the polarity filter is what emptied it', () => {
      mocks.app.data.acquisition.polarity = '+'
      const wrapper = mountPane()

      expect(tableHidden(wrapper)).toBe(false)
      expect(wrapper.text()).toContain('No raw files on this page have the chosen polarity')
      expect(wrapper.text()).toContain('0 of 2 shown (filtered)')
      expect(wrapper.find('.empty-list').exists()).toBe(false)
      expect(labels(wrapper)).toEqual(['Clear filters'])
    })

    // The search is the server's: the page it answers holds only matches, and
    // the pane filters none of them out again.
    it('lists the page the search answered as it is, with no page hint', () => {
      mocks.app.data.acquisition.search = 'nothing-is-called-this'
      mocks.app.data.acquisition.searchQuery = 'nothing-is-called-this'
      const wrapper = mountPane()

      const table = wrapper.findComponent({ name: 'DataTable' })
      expect(table.props('value').map((row) => row.sample_file_id)).toEqual(['a', 'b'])
      expect(wrapper.find('.filter-hint').classes()).toContain('hidden')
    })

    // An empty answer to a search is about the whole range, as an empty range
    // is: the range named, the wider ones and the way back a click away.
    it('names the search and the range when the search found nothing', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.search = 'spring'
      mocks.app.data.acquisition.searchQuery = 'spring'
      const wrapper = mountPane()

      expect(tableHidden(wrapper)).toBe(true)
      expect(explanation(wrapper)).toContain('No raw files match "spring" in the last 24 hours')
      expect(labels(wrapper)).toEqual(['Show last 7 days', 'Show all time', 'Clear filters'])
    })

    it('names the status filter beside the search', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.searchQuery = 'spring'
      mocks.app.data.acquisition.processingStatus = ['failed']
      const wrapper = mountPane()

      expect(explanation(wrapper)).toContain(
        'No raw files with the chosen status match "spring" in the last 24 hours'
      )
    })

    // Under all time a search that finds nothing is not a server with no
    // files: clearing it is the way out, not importing.
    it('does not link the import guide while a search narrows all time', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      mocks.app.data.acquisition.searchQuery = 'spring'
      const wrapper = mountPane()

      expect(explanation(wrapper)).toContain('No raw files match "spring"')
      expect(guideLink(wrapper)).toBeUndefined()
      expect(labels(wrapper)).toEqual(['Clear filters'])
    })

    // The status filter narrows the query itself, so an empty answer under it
    // is about the whole range.
    it('names the status filter when it is what emptied the answer', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.processingStatus = ['failed']
      const wrapper = mountPane()

      expect(wrapper.text()).toContain('No raw files with the chosen status in the last 24 hours')
      expect(labels(wrapper)).toContain('Clear filters')
    })

    // Before the first answer there is nothing to explain, and offering the
    // wider ranges would invite the wider load the default exists to avoid.
    it('waits for the first answer before saying anything', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.loaded = false
      mocks.app.data.acquisition.pending = true
      const wrapper = mountPane()

      expect(wrapper.findComponent({ name: 'ProgressSpinner' }).exists()).toBe(true)
      expect(explanation(wrapper)).not.toContain('No raw files')
      expect(labels(wrapper)).toEqual([])
    })

    it('waits while a wider range is loading', async () => {
      mocks.app.data.acquisition.list = []
      const wrapper = mountPane()
      expect(labels(wrapper)).toEqual(['Show last 7 days', 'Show all time'])

      mocks.app.data.acquisition.pending = true
      await wrapper.vm.$nextTick()

      expect(wrapper.findComponent({ name: 'ProgressSpinner' }).exists()).toBe(true)
      expect(labels(wrapper)).toEqual([])
    })

    // A failed load is not an empty week, and must not invite widening.
    it('says a failed load is one, and offers to try again', async () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.loaded = false
      mocks.app.data.acquisition.loadError = new Error('offline')
      const wrapper = mountPane()

      expect(explanation(wrapper)).toContain('Could not load the raw files')
      expect(explanation(wrapper)).not.toContain('No raw files')
      expect(labels(wrapper)).toEqual([])

      await button(wrapper, 'Retry').vm.$emit('click')
      expect(mocks.app.data.acquisition.load).toHaveBeenCalled()
    })

    // The failure stays recorded until an answer lands, so a retry in flight
    // has both the error and a request out: the spinner is what shows.
    it('shows the spinner, not the failure, while a retry is out', () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.loaded = false
      mocks.app.data.acquisition.loadError = new Error('offline')
      mocks.app.data.acquisition.pending = true
      const wrapper = mountPane()

      expect(wrapper.findComponent({ name: 'ProgressSpinner' }).exists()).toBe(true)
      expect(explanation(wrapper)).not.toContain('Could not load the raw files')
      expect(button(wrapper, 'Retry')).toBeUndefined()
    })

    // Unlike the toolbar's clear, which also puts the time range back: a range
    // the user just widened to is kept.
    it('clears the filters but keeps the range', async () => {
      mocks.app.data.acquisition.list = []
      mocks.app.data.acquisition.time.mode = 'All time'
      mocks.app.data.acquisition.search = 'x'
      mocks.app.data.acquisition.searchQuery = 'x'
      mocks.app.data.acquisition.polarity = '+'
      mocks.app.data.acquisition.processingStatus = ['failed']
      const wrapper = mountPane()

      await button(wrapper, 'Clear filters').vm.$emit('click')

      expect(mocks.app.data.acquisition.clearSearch).toHaveBeenCalled()
      expect(mocks.app.data.acquisition.search).toBe('')
      expect(mocks.app.data.acquisition.searchQuery).toBe('')
      expect(mocks.app.data.acquisition.polarity).toBe('')
      expect(mocks.app.data.acquisition.processingStatus).toBeNull()
      expect(mocks.app.data.acquisition.time.mode).toBe('All time')
      expect(mocks.app.data.acquisition.resetFilters).not.toHaveBeenCalled()
    })
  })

  describe('the Re-process confirmation', () => {
    const TODAY =
      "Are you sure you want to re-process the selected files? This deletes the files' " +
      'samples and creates them again, using the ionization modes as they are defined ' +
      'now. A file that someone has made a sample from in a batch of their own is not ' +
      're-processed.'
    const LOSS =
      "Assignments made by hand and verdicts on these files' samples are deleted with them. " +
      'A batch peak that only these files had is removed, with any pin or verdict on it.'

    // The dialog collapses whitespace, and so does the comparison.
    const asShown = (text) => text.replace(/\s+/g, ' ').trim()

    const reprocess = () => {
      mocks.app.data.acquisition.selected = [file('a', 'Orbi-Lab1')]
      const wrapper = mountPane()
      const menu = wrapper.findComponent({ name: 'ContextMenu' })
      menu
        .props('model')
        .find((item) => item.label === 'Re-process')
        .command()
      expect(mocks.confirm.require).toHaveBeenCalledTimes(1)
      return mocks.confirm.require.mock.calls[0][0]
    }

    // Re-processing deletes the files' samples and makes them again; with
    // assignment on, what was decided by hand and a batch peak only these
    // files had go with them (#3777), and the dialog says so.
    it('says what goes with the samples where peak assignment is on', () => {
      mocks.peakAssignment = true

      const { message } = reprocess()

      expect(asShown(message)).toBe(`${TODAY} ${LOSS}`)
    })

    // Elsewhere there is nothing of the kind to lose: the message is the old one.
    it('keeps the message as it was where peak assignment is off', () => {
      const { message } = reprocess()

      expect(asShown(message)).toBe(TODAY)
      expect(message).not.toContain('batch peak')
    })
  })

  // A TOF instrument's records list the lines each fit was made on, which
  // the calibration trend reads: it is offered for the instrument focused,
  // when that is a TOF one.
  describe('the calibration trend', () => {
    const trendButton = (wrapper) =>
      wrapper
        .findAllComponents({ name: 'Button' })
        .find((b) => b.props('label') === 'Calibration trend')
    const trendDialog = (wrapper) => wrapper.findComponent({ name: 'DialogCalibrationTrend' })

    it('is offered for a TOF instrument and opens its trend', async () => {
      mocks.app.data.instrument.focused = { instrument: 'Tof-Lab2' }
      const wrapper = mountPane()

      expect(trendButton(wrapper).props('disabled')).toBe(false)
      expect(trendDialog(wrapper).props('visible')).toBe(false)
      await trendButton(wrapper).vm.$emit('click')

      expect(trendDialog(wrapper).props('visible')).toBe(true)
      expect(trendDialog(wrapper).props('instrument')).toBe('Tof-Lab2')
    })

    it('is not offered for an Orbitrap, nor with no instrument focused', () => {
      mocks.app.data.instrument.focused = { instrument: 'Orbi-Lab1' }
      expect(trendButton(mountPane()).props('disabled')).toBe(true)

      mocks.app.data.instrument.focused = null
      const wrapper = mountPane()
      expect(trendButton(wrapper).props('disabled')).toBe(true)
      expect(trendDialog(wrapper).props('instrument')).toBeNull()
    })

    it("opens on the polarity of the instrument's latest file listed", () => {
      mocks.app.data.acquisition.list = [
        { ...file('c', 'Orbi-Lab1'), polarity: '-' },
        { ...file('d', 'Tof-Lab2'), polarity: '+' },
        { ...file('e', 'Tof-Lab2'), polarity: '-' }
      ]
      mocks.app.data.instrument.focused = { instrument: 'Tof-Lab2' }

      expect(trendDialog(mountPane()).props('polarity')).toBe('+')
    })

    it('opens on the polarity the list is filtered to', () => {
      mocks.app.data.acquisition.list = [{ ...file('d', 'Tof-Lab2'), polarity: '+' }]
      mocks.app.data.acquisition.polarity = '-'
      mocks.app.data.instrument.focused = { instrument: 'Tof-Lab2' }

      expect(trendDialog(mountPane()).props('polarity')).toBe('-')
    })

    it('opens on the negative polarity when no file says otherwise', () => {
      mocks.app.data.acquisition.list = [{ ...file('d', 'Tof-Lab2'), polarity: '+-' }]
      mocks.app.data.instrument.focused = { instrument: 'Tof-Lab2' }

      expect(trendDialog(mountPane()).props('polarity')).toBe('-')
    })
  })
})

// The virtual scroller slices rows by a fixed height, which the density moves.
describe('the row height', () => {
  it("asks the density for the virtual scroller's row height", () => {
    mocks.app = makeApp()
    mocks.sampleLinks = reactive({ picker: null })
    mountPane()
    expect(mocks.app.ui.density.rowHeight).toHaveBeenCalledWith(28)
  })
})

describe("a file row's menu from the keyboard", () => {
  beforeEach(() => {
    mocks.app = makeApp()
  })

  it('keeps the menu keys from the row, which would cancel them', () => {
    const table = mountPane().findComponent({ name: 'DataTable' })
    expect(keysReachingRow(table.element)).toEqual(['F10', 'ArrowDown'])
  })

  it('opens under the row, in the menu that gives the focus back to it', async () => {
    const wrapper = mountPane()
    const show = vi
      .spyOn(wrapper.getComponent(BaseContextMenu).vm.$.exposed, 'show')
      .mockImplementation(() => {})
    const row = document.createElement('tr')
    row.getBoundingClientRect = () => ({ left: 10, bottom: 80 })
    const originalEvent = new MouseEvent('contextmenu', { clientY: 900, cancelable: true })
    row.dispatchEvent(originalEvent)
    const [data] = mocks.app.data.acquisition.list
    await wrapper
      .findComponent({ name: 'DataTable' })
      .vm.$emit('rowContextmenu', { data, originalEvent })

    expect(mocks.app.data.acquisition.selected).toEqual([data])
    expect(show).toHaveBeenCalledOnce()
    expect(show.mock.calls[0][0].clientY).toBe(80)
  })
})
