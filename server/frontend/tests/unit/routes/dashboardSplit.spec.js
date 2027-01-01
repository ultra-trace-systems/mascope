import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import PrimeVue from 'primevue/config'
import Splitter from 'primevue/splitter'

// The dashboard's column splitter takes its default from its own width, and
// keeps the sizes its divider is left at (MAS-158): PrimeVue's Splitter and the
// split store, both real, in the two layouts.

const mocks = vi.hoisted(() => ({ app: null, assignment: true }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return mocks.assignment
  }
}))
const stubs = vi.hoisted(
  () =>
    (...names) =>
      Object.fromEntries(names.map((name) => [name, { name, template: '<div />' }]))
)
vi.mock('@/lib/panes', () =>
  stubs(
    'PaneProgress',
    'PaneBrowserSample',
    'PaneBrowserMatch',
    'PaneDetail',
    'PaneTabMatch',
    'PaneTabAcquisitions',
    'PaneRecent',
    'PaneTabSample',
    'PaneTabBatch',
    'SampleStrip'
  )
)
vi.mock('@/lib/toolbars', () => stubs('ToolbarAppFilters'))
vi.mock('@/lib/sidebar', () => stubs('AppSidebar', 'MainAreaEmpty'))
vi.mock('@/lib/help', () => stubs('HelpPopover'))
vi.mock('@/lib/scope', () => stubs('ScopeStrip'))

import Dashboard from '@/routes/Dashboard.vue'
import { useSplit, defaultSplit, LEFT_COLUMN } from '@/stores/ui/split'

let observers = []
vi.stubGlobal(
  'ResizeObserver',
  class {
    constructor(callback) {
      this.callback = callback
      observers.push(this)
    }
    observe(element) {
      this.element = element
    }
    disconnect() {
      this.element = null
    }
  }
)
/** What the browser does when the splitter's width becomes `width`. */
const resizeTo = async (width) => {
  observers[0].callback([{ contentRect: { width } }])
  await nextTick()
}

let wrapper, pinia
const mountDashboard = () => {
  pinia = createPinia()
  setActivePinia(pinia)
  mocks.app = reactive({
    data: {
      batch: { focused: { sample_batch_id: 'sb-1' } },
      sample: { list: [], focused: null },
      match: { visualized: { ion: null } }
    },
    ui: {
      tab: { active: 'batch' },
      destination: { active: null },
      split: useSplit(),
      help: { docUrl: () => '', bottom: () => ({}) }
    }
  })
  wrapper = mount(Dashboard, {
    global: { plugins: [PrimeVue], directives: { tooltip: {} }, stubs: { Panel: true } }
  })
}

/** The percents a splitter's own two panels are drawn at. */
const drawn = (splitter) =>
  [...splitter.element.children]
    .filter((child) => child.dataset.pcName === 'splitterpanel')
    .map((panel) => parseFloat(panel.style.flexBasis.replace('calc(', '')))
const expectDrawn = (splitter, sizes) =>
  drawn(splitter).forEach((percent, i) => expect(percent).toBeCloseTo(sizes[i], 2))

beforeEach(() => {
  localStorage.clear()
  observers = []
})
afterEach(() => {
  wrapper.unmount()
  disposePinia(pinia)
})

describe.each([
  ['main', true, 'mascope-main-split'],
  ['columns', false, 'mascope-dashboard-split']
])('the %s splitter', (name, assignment, key) => {
  const rule = LEFT_COLUMN[name]
  const columns = () => wrapper.findAllComponents(Splitter)[0]
  beforeEach(() => {
    mocks.assignment = assignment
  })

  it('is drawn at the default for its width, and again as the width changes', async () => {
    mountDashboard()
    expect(observers[0].element).toBe(columns().element)
    await resizeTo(1171)
    expectDrawn(columns(), defaultSplit(1171, rule))
    await resizeTo(2267)
    expectDrawn(columns(), defaultSplit(2267, rule))
  })

  it('keeps the sizes its divider is left at, at any width', async () => {
    mountDashboard()
    await resizeTo(1171)
    columns().vm.$emit('resizeend', { sizes: [35, 65] })
    await resizeTo(2267)
    expectDrawn(columns(), [35, 65])
    expect(JSON.parse(localStorage.getItem(key))).toEqual([35, 65])
  })

  it('is drawn at the stored sizes, whatever its width', async () => {
    localStorage.setItem(key, '[30,70]')
    mountDashboard()
    await resizeTo(1171)
    expectDrawn(columns(), [30, 70])
  })

  it('does not keep a default for the Tab that reaches its divider', async () => {
    mountDashboard()
    await resizeTo(1171)
    await columns().find('[role="separator"] > div').trigger('keyup', { code: 'Tab' })
    expect(localStorage.getItem(key)).toBeNull()
  })

  it('stops watching its width when the dashboard goes', () => {
    mountDashboard()
    wrapper.unmount()
    expect(observers[0].element).toBeNull()
  })
})

describe('the rows of the targeted layout', () => {
  beforeEach(() => {
    mocks.assignment = false
  })
  const rows = () => wrapper.findAllComponents(Splitter)[1]

  it('start at halves and keep the sizes their divider is left at', () => {
    mountDashboard()
    expectDrawn(rows(), [50, 50])
    rows().vm.$emit('resizeend', { sizes: [20, 80] })
    expect(JSON.parse(localStorage.getItem('mascope-browser-split'))).toEqual([20, 80])
  })

  it('are drawn at the stored sizes', () => {
    localStorage.setItem('mascope-browser-split', '[20,80]')
    mountDashboard()
    expectDrawn(rows(), [20, 80])
  })
})
