import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import PrimeVue from 'primevue/config'
import Tooltip from 'primevue/tooltip'

// The Batch, Sample and Match tabs are disabled until there is something to
// show in them, and each says what that something is: in a tooltip, and as
// its accessible description. PrimeVue turns pointer events off on a disabled
// tab, so the dashboard turns them back on for its tabs, and has to stop the
// click that lets through itself.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/features', () => ({ peakAssignmentEnabled: false }))

// Hoisted with the mocks that use it: a factory runs before the file body.
const stub = vi.hoisted(() => (name) => ({
  name,
  props: ['active'],
  template: `<div class="${name}" />`
}))
vi.mock('@/lib/panes', () => ({
  PaneProgress: stub('PaneProgress'),
  PaneBrowserSample: stub('PaneBrowserSample'),
  PaneBrowserMatch: stub('PaneBrowserMatch'),
  PaneTabMatch: stub('PaneTabMatch'),
  PaneTabAcquisitions: stub('PaneTabAcquisitions'),
  PaneFindSamples: stub('PaneFindSamples'),
  PaneRecent: stub('PaneRecent'),
  PaneTabSample: stub('PaneTabSample'),
  PaneTabBatch: stub('PaneTabBatch')
}))
vi.mock('@/lib/toolbars', () => ({ ToolbarAppFilters: stub('ToolbarAppFilters') }))
vi.mock('@/lib/sidebar', () => ({
  AppSidebar: stub('AppSidebar'),
  MainAreaEmpty: stub('MainAreaEmpty')
}))
vi.mock('@/lib/scope', () => ({ ScopeStrip: stub('ScopeStrip') }))
vi.mock('@/lib/help', () => ({
  HelpPopover: stub('HelpPopover')
}))

import Dashboard from '@/routes/Dashboard.vue'

// jsdom has none. What the dashboard does with it: dashboardSplit.spec.js.
vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
)

const BATCH = { sample_batch_id: 'sb-1', sample_batch_name: 'Batch 1' }
const SAMPLE = { sample_item_id: 'si-1', sample_item_name: 'Sample 1' }

// What each tab says enables it.
const REASONS = [
  ['Batch', 'Open a batch with samples'],
  ['Sample', 'Select a sample'],
  ['Match', 'Open a match from the ion table']
]

// Dispatched rather than triggered, so that `defaultPrevented` can be read
// back: whether the guard let the event through is the point.
const dispatch = (element, type, init = {}) => {
  const Event = type === 'keydown' ? KeyboardEvent : MouseEvent
  const event = new Event(type, { bubbles: true, cancelable: true, ...init })
  element.element.dispatchEvent(event)
  return event
}

function makeApp({
  batch = null,
  samples = [],
  sample = null,
  ion = null,
  destination = null
} = {}) {
  const app = reactive({
    data: {
      batch: { focused: batch },
      sample: { list: samples, focused: sample },
      match: { visualized: { ion } }
    },
    ui: {
      tab: { active: 'batch', moved: null, pick: vi.fn((tab) => (app.ui.tab.active = tab)) },
      destination: { active: destination },
      split: { columns: [50, 50], rows: [50, 50] },
      help: { docUrl: (path = '') => `/docs/${path}`, bottom: () => ({}) }
    }
  })
  return app
}

// The layout around the tabs is not under test; the tabs themselves are the
// real PrimeVue components, since what is asserted is how they render.
const passthrough = { template: '<div><slot /></div>' }
const mountDashboard = () =>
  mount(Dashboard, {
    attachTo: document.body,
    global: {
      plugins: [PrimeVue],
      directives: { tooltip: Tooltip },
      stubs: { Splitter: passthrough, SplitterPanel: passthrough, Panel: passthrough }
    }
  })

const tab = (wrapper, label) =>
  wrapper.findAll('[role="tab"]').find((candidate) => candidate.text().includes(label))

// The tooltip opens on a zero-delay timer, into the document body.
const hover = async (element) => {
  await element.trigger('mouseenter')
  await new Promise((resolve) => setTimeout(resolve, 0))
}
const tooltips = () =>
  [...document.body.querySelectorAll('[role="tooltip"]')].map((node) => node.textContent.trim())

let wrapper

afterEach(() => {
  wrapper?.unmount()
  document.body.innerHTML = ''
})

describe('the disabled dashboard tabs', () => {
  beforeEach(() => {
    mocks.app = makeApp()
  })

  it('are disabled until there is something to show', () => {
    wrapper = mountDashboard()

    for (const label of ['Batch', 'Sample', 'Match']) {
      expect(tab(wrapper, label).attributes('data-p-disabled')).toBe('true')
    }
  })

  it('carry a tooltip', () => {
    wrapper = mountDashboard()

    for (const label of ['Batch', 'Sample', 'Match']) {
      expect(tab(wrapper, label).attributes('data-pd-tooltip')).toBe('true')
    }
  })

  it.each(REASONS)('say what enables the %s tab when hovered', async (label, reason) => {
    wrapper = mountDashboard()

    await hover(tab(wrapper, label))

    expect(tooltips()).toContain(reason)
  })

  // PrimeVue's base style turns pointer events off on a disabled tab, which
  // would also keep the tooltip from ever opening; the dashboard turns them
  // back on. Rendered as a div rather than a button for the same reason: a
  // disabled button gets no hover in every browser.
  it('keep their pointer events, and are not buttons', () => {
    wrapper = mountDashboard()

    const batch = tab(wrapper, 'Batch')
    expect(batch.element.tagName).toBe('DIV')
    expect(batch.classes()).toContain('p-disabled')
    expect(batch.attributes('disabled')).toBeUndefined()
  })

  // PrimeVue's Tab puts the disabled state on a button only, so on a div the
  // dashboard says it itself - and the reason with it, since the tooltip is
  // for the pointer alone. The reason describes the tab from outside it: text
  // inside a tab joins its accessible name, and would be read twice.
  it('say so to assistive tech, with the reason', () => {
    wrapper = mountDashboard()

    for (const [label, reason] of REASONS) {
      const element = tab(wrapper, label)
      expect(element.attributes('aria-disabled')).toBe('true')
      const description = document.getElementById(element.attributes('aria-describedby'))
      expect(description.textContent.trim()).toBe(reason)
      expect(element.text()).not.toContain(reason)
    }
  })

  // With pointer events back on, the click reaches PrimeVue's Tab, which would
  // happily activate it.
  it('do not open when clicked', async () => {
    wrapper = mountDashboard()

    await tab(wrapper, 'Sample').trigger('click')
    await tab(wrapper, 'Match').find('span').trigger('click')

    expect(mocks.app.ui.tab.active).toBe('batch')
  })

  it('do not open on Enter or Space, which are stopped before PrimeVue sees them', async () => {
    wrapper = mountDashboard()
    const sample = tab(wrapper, 'Sample')

    expect(dispatch(sample, 'keydown', { code: 'Enter' }).defaultPrevented).toBe(true)
    expect(dispatch(sample, 'keydown', { code: 'NumpadEnter' }).defaultPrevented).toBe(true)
    expect(dispatch(sample, 'keydown', { code: 'Space' }).defaultPrevented).toBe(true)
    await nextTick()

    expect(mocks.app.ui.tab.active).toBe('batch')
  })

  // A tabindex="-1" div takes focus on mousedown, which is how a pointer would
  // land focus on a disabled tab in the first place.
  it('do not take focus from a mousedown', () => {
    wrapper = mountDashboard()

    expect(dispatch(tab(wrapper, 'Batch'), 'mousedown').defaultPrevented).toBe(true)
  })

  // Only the keys that would activate the tab are stopped: a tab can hold
  // focus as it becomes disabled, and the keyboard must still lead out of it.
  it('let every other key through', () => {
    wrapper = mountDashboard()
    const sample = tab(wrapper, 'Sample')

    for (const code of ['Tab', 'Escape']) {
      expect(dispatch(sample, 'keydown', { code }).defaultPrevented).toBe(false)
    }
  })
})

describe('the enabled dashboard tabs', () => {
  beforeEach(() => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE], sample: SAMPLE, ion: { id: 1 } })
  })

  it('carry no tooltip', async () => {
    wrapper = mountDashboard()

    const batch = tab(wrapper, 'Batch')
    expect(batch.attributes('data-p-disabled')).toBe('false')
    expect(batch.attributes('data-pd-tooltip')).toBeUndefined()

    await hover(batch)
    expect(tooltips()).toEqual([])
  })

  it('take focus from a mousedown', () => {
    wrapper = mountDashboard()

    expect(dispatch(tab(wrapper, 'Batch'), 'mousedown').defaultPrevented).toBe(false)
  })

  // The guard stops clicks on disabled tabs only; an enabled tab still opens.
  it('open when clicked', async () => {
    wrapper = mountDashboard()

    await tab(wrapper, 'Batch').trigger('click')
    expect(mocks.app.ui.tab.active).toBe('batch')

    await tab(wrapper, 'Sample').find('span').trigger('click')
    expect(mocks.app.ui.tab.active).toBe('sample')
    // As the user's own pick, which the tab store keeps for a moment.
    expect(mocks.app.ui.tab.pick.mock.calls).toEqual([['sample']])
  })

  it('open when the store moves, which is no pick, and flash the one moved to', async () => {
    wrapper = mountDashboard()
    const flashing = () => wrapper.findAll('.tab-moved').map((element) => element.text())
    expect(flashing()).toEqual([])

    mocks.app.ui.tab.active = 'match'
    mocks.app.ui.tab.moved = 'match'
    await nextTick()

    expect(tab(wrapper, 'Match').attributes('aria-selected')).toBe('true')
    expect(flashing()).toEqual(['Match'])
    expect(mocks.app.ui.tab.pick).not.toHaveBeenCalled()

    mocks.app.ui.tab.moved = 'batch'
    await nextTick()
    expect(flashing()).toEqual(['Batch'])
  })

  it('gain their tooltip back when disabled again', async () => {
    wrapper = mountDashboard()

    mocks.app.data.sample.focused = null
    await nextTick()

    const sample = tab(wrapper, 'Sample')
    expect(sample.attributes('data-p-disabled')).toBe('true')
    expect(sample.attributes('aria-disabled')).toBe('true')
    await hover(sample)
    expect(tooltips()).toContain('Select a sample')
  })

  // The visualized ion is cleared while the keyboard is on the Match tab: the
  // tab is disabled under the focus it holds, and Tab must still lead away.
  it('can be left by keyboard after becoming disabled while focused', async () => {
    wrapper = mountDashboard()
    const match = tab(wrapper, 'Match')
    match.element.focus()
    expect(document.activeElement).toBe(match.element)

    mocks.app.data.match.visualized.ion = null
    await nextTick()
    expect(match.attributes('data-p-disabled')).toBe('true')

    expect(dispatch(match, 'keydown', { code: 'Tab' }).defaultPrevented).toBe(false)
    expect(dispatch(match, 'keydown', { code: 'Enter' }).defaultPrevented).toBe(true)
  })
})

// Raw files is a destination of the sidebar now, not a chart tab: the main
// area shows it, or Recent, in place of the open batch (MAS-712).
describe('the main area', () => {
  const shown = (wrapper, name) => {
    const found = wrapper.find(`.${name}`)
    return found.exists() && found.element.style.display !== 'none'
  }
  const batchView = (wrapper) => wrapper.find('#charts').element.closest('[style]')

  it('has no Raw files tab among the chart tabs', () => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE] })
    wrapper = mountDashboard()

    const labels = wrapper.findAll('[role="tab"]').map((candidate) => candidate.text())
    expect(labels).toEqual(['Batch', 'Sample', 'Match'])
  })

  it('shows Raw files when it is the destination, and tells it so', () => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE], destination: 'raw-files' })
    wrapper = mountDashboard()

    expect(shown(wrapper, 'PaneTabAcquisitions')).toBe(true)
    expect(wrapper.findComponent({ name: 'PaneTabAcquisitions' }).props('active')).toBe(true)
    expect(batchView(wrapper).style.display).toBe('none')
    expect(wrapper.find('.PaneRecent').exists()).toBe(false)
  })

  it('shows Recent when it is the destination', () => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE], destination: 'recent' })
    wrapper = mountDashboard()

    expect(shown(wrapper, 'PaneRecent')).toBe(true)
    expect(shown(wrapper, 'PaneTabAcquisitions')).toBe(false)
    expect(batchView(wrapper).style.display).toBe('none')
  })

  it('mounts the finder only while it is the destination', async () => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE] })
    wrapper = mountDashboard()
    expect(wrapper.find('.PaneFindSamples').exists()).toBe(false)

    mocks.app.ui.destination.active = 'find-samples'
    await nextTick()
    expect(shown(wrapper, 'PaneFindSamples')).toBe(true)
    expect(shown(wrapper, 'PaneTabAcquisitions')).toBe(false)
    expect(batchView(wrapper).style.display).toBe('none')
  })

  // Raw files stays mounted behind the batch, as it did as a tab, and is told
  // it is off screen.
  it('shows the open batch with no destination, Raw files kept behind it', async () => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE], destination: 'raw-files' })
    wrapper = mountDashboard()

    mocks.app.ui.destination.active = null
    await nextTick()

    expect(batchView(wrapper).style.display).toBe('')
    expect(wrapper.find('.PaneTabAcquisitions').exists()).toBe(true)
    expect(shown(wrapper, 'PaneTabAcquisitions')).toBe(false)
    expect(wrapper.findComponent({ name: 'PaneTabAcquisitions' }).props('active')).toBe(false)
    expect(wrapper.find('.MainAreaEmpty').exists()).toBe(false)
  })

  it('says what to do next when no batch is open', () => {
    mocks.app = makeApp()
    wrapper = mountDashboard()

    expect(wrapper.find('.MainAreaEmpty').exists()).toBe(true)
    expect(batchView(wrapper).style.display).toBe('none')
  })

  it('draws the sidebar beside it', () => {
    mocks.app = makeApp()
    wrapper = mountDashboard()

    expect(wrapper.find('.AppSidebar').exists()).toBe(true)
  })

  // The scope strip sits over the open batch, and goes with it.
  it('draws the scope strip over the open batch alone', async () => {
    mocks.app = makeApp({ batch: BATCH, samples: [SAMPLE] })
    wrapper = mountDashboard()
    expect(wrapper.find('.ScopeStrip').exists()).toBe(true)

    mocks.app.ui.destination.active = 'raw-files'
    await nextTick()
    expect(wrapper.find('.ScopeStrip').exists()).toBe(false)
  })

  it('draws no scope strip with no batch open', () => {
    mocks.app = makeApp()
    wrapper = mountDashboard()

    expect(wrapper.find('.ScopeStrip').exists()).toBe(false)
  })
})
