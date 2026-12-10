import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// The Sample tab with peak-centric assignment on: the inspector in a column of
// its own, the whole height of the tab, beside the spectrum over the assignment
// time series (or the composition search, while the inspector asks for it).

const flags = vi.hoisted(() => ({ on: true }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return flags.on
  }
}))

vi.mock('@/lib/panes', () => ({
  PaneBrowserPeak: { template: '<div class="peak-browser" />' },
  PanePeakAssign: {
    props: ['showSearch'],
    emits: ['update:showSearch'],
    template: '<div class="inspector" />'
  },
  PanePeakSearch: { props: ['embedded'], template: '<div class="search" />' }
}))

vi.mock('@/lib/charts', () => ({
  ChartSampleSpectrum: { template: '<div class="spectrum" />' },
  ChartAssignmentTimeseries: { template: '<div class="timeseries" />' }
}))

const { ChartSampleSpectrum, ChartAssignmentTimeseries } = await import('@/lib/charts')
const { PanePeakAssign, PanePeakSearch, PaneBrowserPeak } = await import('@/lib/panes')
const { default: PaneTabSample } = await import('@/lib/panes/PaneTabSample.vue')
const { usePeakSearch } = await import('@/lib/panes/PanePeakAssign/stores/peakSearch.js')

// A splitter says which way it splits and where it saves its sizes; a panel
// holds its slot.
const SplitterStub = {
  name: 'SplitterStub',
  props: ['layout', 'stateKey', 'stateStorage'],
  emits: ['resizeend'],
  template:
    '<div class="splitter" :data-layout="layout ?? \'horizontal\'" :data-key="stateKey">' +
    '<slot /></div>'
}
const STUBS = {
  Splitter: SplitterStub,
  SplitterPanel: {
    name: 'PanelStub',
    props: ['size', 'minSize'],
    template: '<div class="panel"><slot /></div>'
  }
}

const mountTab = () => mount(PaneTabSample, { global: { stubs: STUBS } })
// What each panel of a splitter holds, in order.
const held = (splitter) =>
  [...splitter.element.children].map((panel) => panel.firstElementChild?.classList[0])
const splitters = (wrapper) => wrapper.findAllComponents({ name: 'SplitterStub' })
const peakSearchOpen = () => (usePeakSearch().open = true)

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
  flags.on = true
})
afterEach(() => vi.clearAllMocks())

describe('PaneTabSample with peak assignment', () => {
  it('puts the inspector in a column of its own, beside the spectrum over the time series', () => {
    const [columns, rows] = splitters(mountTab())

    expect(columns.attributes('data-layout')).toBe('horizontal')
    expect(held(columns)).toEqual(['inspector', 'splitter'])
    expect(rows.attributes('data-layout')).toBe('vertical')
    expect(held(rows)).toEqual(['spectrum', 'timeseries'])
  })

  // The rows are the stack the tab has always saved (spectrum over what is
  // below it), so they keep that key and the ratio a user set on it; the
  // column is saved apart.
  it('saves the column apart from the rows', () => {
    const [columns, rows] = splitters(mountTab())

    expect(columns.attributes('data-key')).toBe('sample-tab-assign-columns')
    expect(rows.attributes('data-key')).toBe('sample-tab-assign-split')
  })

  // The charts fill their rows and follow them by themselves
  // (BaseChartPlotly), so the tab hands them no height.
  it('hands the charts no height', () => {
    const wrapper = mountTab()

    expect(wrapper.findComponent(ChartSampleSpectrum).attributes('height')).toBeUndefined()
    expect(wrapper.findComponent(ChartAssignmentTimeseries).attributes('height')).toBeUndefined()
  })

  // The search scrolls its results in what its row leaves them, so the tab
  // hands it no height, and works none out from the window or the row.
  it('hands the search no height', () => {
    peakSearchOpen()
    const wrapper = mountTab()

    expect(wrapper.findAllComponents({ name: 'PanelStub' }).at(-1).find('.search').exists()).toBe(
      true
    )
    expect(wrapper.findComponent(PanePeakSearch).attributes('height')).toBeUndefined()
  })

  it('shows the search in place of the time series while the inspector asks for it', async () => {
    const wrapper = mountTab()

    wrapper.findComponent(PanePeakAssign).vm.$emit('update:showSearch', true)
    await wrapper.vm.$nextTick()

    expect(held(splitters(wrapper)[1])).toEqual(['spectrum', 'search'])
  })

  // The sample ledger's Curate opens the search from another tab's pane,
  // through the store; the tab closes it when it goes, as its own state did.
  it('shows the search when the ledger asks for it, and closes it when it goes', async () => {
    const search = usePeakSearch()
    search.open = true
    const wrapper = mountTab()
    expect(held(splitters(wrapper)[1])).toEqual(['spectrum', 'search'])
    expect(wrapper.findComponent(PanePeakAssign).props('showSearch')).toBe(true)

    wrapper.unmount()
    expect(search.open).toBe(false)
  })
})

// With peak-centric assignment off: the spectrum over the peak ledger and the
// composition search, side by side, each under its pane header.
describe('PaneTabSample without peak assignment', () => {
  beforeEach(() => (flags.on = false))

  it('is the spectrum over the ledger and the search', () => {
    const [rows] = splitters(mountTab())

    expect(rows.attributes('data-layout')).toBe('vertical')
    expect(rows.attributes('data-key')).toBe('sample-tab-split')
    expect(held(rows)).toEqual(['spectrum', 'row'])
  })

  // Both fill the row under their pane headers and scroll in what is left, so
  // nothing here is a pixel height for those headers.
  it('hands the ledger and the search no height', () => {
    const wrapper = mountTab()

    expect(wrapper.findComponent(PaneBrowserPeak).attributes('height')).toBeUndefined()
    expect(wrapper.findComponent(PanePeakSearch).attributes('height')).toBeUndefined()
  })
})
