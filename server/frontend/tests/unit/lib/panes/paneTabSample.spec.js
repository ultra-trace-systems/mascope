import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// The Sample tab of the targeted layout, drawn with peak assignment off. With
// assignment on there is no Sample tab: the inspector, the spectrum and the time
// series are the detail column's (paneDetail.spec.js).

vi.mock('@/lib/panes', () => ({
  PaneBrowserPeak: { template: '<div class="peak-browser" />' },
  PanePeakSearch: { props: ['embedded'], template: '<div class="search" />' }
}))

vi.mock('@/lib/charts', () => ({
  ChartSampleSpectrum: { template: '<div class="spectrum" />' }
}))

const { PanePeakSearch, PaneBrowserPeak } = await import('@/lib/panes')
const { default: PaneTabSample } = await import('@/lib/panes/PaneTabSample.vue')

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

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
})
afterEach(() => vi.clearAllMocks())

// With peak-centric assignment off: the spectrum over the peak ledger and the
// composition search, side by side, each under its pane header.
describe('PaneTabSample without peak assignment', () => {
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
