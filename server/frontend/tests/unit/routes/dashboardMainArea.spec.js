import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

// With peak assignment on, the open batch is the chemistry-first main area
// (MAS-713): three columns and no tabs - the sample strip, the ledger, the
// detail - the ledger and the detail in a splitter of their own. With it off,
// the targeted layout and its tabs (Dashboard.spec.js).

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: true }))

const stub = vi.hoisted(() => (name) => ({
  name,
  props: ['active'],
  template: `<div class="${name}" />`
}))
vi.mock('@/lib/panes', () => ({
  PaneProgress: stub('PaneProgress'),
  PaneBrowserSample: stub('PaneBrowserSample'),
  PaneBrowserMatch: stub('PaneBrowserMatch'),
  PaneDetail: stub('PaneDetail'),
  PaneTabMatch: stub('PaneTabMatch'),
  PaneTabAcquisitions: stub('PaneTabAcquisitions'),
  PaneRecent: stub('PaneRecent'),
  PaneTabSample: stub('PaneTabSample'),
  PaneTabBatch: stub('PaneTabBatch'),
  SampleStrip: stub('SampleStrip')
}))
vi.mock('@/lib/toolbars', () => ({ ToolbarAppFilters: stub('ToolbarAppFilters') }))
vi.mock('@/lib/sidebar', () => ({
  AppSidebar: stub('AppSidebar'),
  MainAreaEmpty: stub('MainAreaEmpty')
}))
vi.mock('@/lib/help', () => ({ HelpPopover: stub('HelpPopover') }))
vi.mock('@/lib/scope', () => ({ ScopeStrip: stub('ScopeStrip') }))

import Dashboard from '@/routes/Dashboard.vue'

function makeApp({ batch = { sample_batch_id: 'sb-1' }, destination = null } = {}) {
  return reactive({
    data: {
      batch: { focused: batch },
      sample: { list: [], focused: null },
      match: { visualized: { ion: null } }
    },
    ui: {
      tab: { active: 'batch' },
      destination: { active: destination },
      split: { left: 40, right: 60, top: 50, bottom: 50, ledger: 42, detail: 58 },
      help: { docUrl: (path = '') => `/docs/${path}`, bottom: () => ({}) }
    }
  })
}

const SplitterStub = {
  name: 'SplitterStub',
  props: ['layout', 'stateKey', 'stateStorage'],
  emits: ['resize'],
  template: '<div class="splitter" :data-key="stateKey"><slot /></div>'
}
const PanelStub = {
  name: 'PanelStub',
  props: ['size', 'minSize'],
  template: '<div class="panel"><slot /></div>'
}

let wrapper
const mountDashboard = (options) => {
  mocks.app = makeApp(options)
  wrapper = mount(Dashboard, {
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: {} },
      stubs: { Splitter: SplitterStub, SplitterPanel: PanelStub, Panel: true }
    }
  })
  return wrapper
}
afterEach(() => wrapper?.unmount())
// Whether v-show leaves an element on screen.
const shown = (element) => !/display: none/.test(element.attributes('style') ?? '')

describe('Dashboard with peak assignment: the chemistry-first main area', () => {
  it('lays the open batch out as the strip, then the ledger beside the detail, with no tabs', () => {
    mountDashboard()
    const main = wrapper.find('.chemistry-main')

    expect(main.exists()).toBe(true)
    expect(shown(main)).toBe(true)
    const [strip, splitter] = main.element.children
    expect(strip.className).toBe('SampleStrip')
    expect(splitter.dataset.key).toBe('mascope-main-split')
    const panels = wrapper.findAllComponents(PanelStub)
    expect(panels.map((panel) => panel.element.firstElementChild.className)).toEqual([
      'PaneBrowserMatch',
      'PaneDetail'
    ])
    expect(panels.map((panel) => panel.props('size'))).toEqual([42, 58])

    expect(wrapper.find('[role="tab"]').exists()).toBe(false)
    expect(wrapper.find('#charts').exists()).toBe(false)
    expect(wrapper.find('.PaneBrowserSample').exists()).toBe(false)
    expect(wrapper.find('.PaneTabBatch').exists()).toBe(false)
    expect(wrapper.find('.PaneTabSample').exists()).toBe(false)
    expect(wrapper.find('.PaneTabMatch').exists()).toBe(false)
  })

  it('keeps the split as it is dragged', () => {
    mountDashboard()
    wrapper.findComponent(SplitterStub).vm.$emit('resize', { sizes: [35, 65] })
    expect(mocks.app.ui.split.ledger).toBe(35)
    expect(mocks.app.ui.split.detail).toBe(65)
  })

  it("gives a sidebar destination the main area, and keeps the batch's in place", () => {
    mountDashboard({ destination: 'recent' })
    expect(wrapper.find('.PaneRecent').exists()).toBe(true)
    expect(shown(wrapper.find('.chemistry-main'))).toBe(false)
  })

  it('says what comes next with no batch open', () => {
    mountDashboard({ batch: null })
    expect(wrapper.find('.MainAreaEmpty').exists()).toBe(true)
    expect(shown(wrapper.find('.chemistry-main'))).toBe(false)
  })
})
