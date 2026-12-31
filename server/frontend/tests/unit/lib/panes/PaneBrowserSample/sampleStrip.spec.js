import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

// The sample strip of the chemistry-first main area (MAS-713): a vertical tab
// on the main area's left edge that counts the batch's samples and names the
// focused one, and opens the sample table in place beside it.

vi.mock('@/lib/panes/PaneBrowserSample/PaneBrowserSample.vue', () => ({
  default: { template: '<div class="sample-table" />' }
}))

let app
vi.mock('@/stores', () => ({ useApp: () => app }))

const { default: SampleStrip } = await import('@/lib/panes/PaneBrowserSample/SampleStrip.vue')
const { useSampleStrip } = await import('@/stores/ui/sampleStrip')

const SAMPLES = [
  { sample_item_id: 's-1', sample_item_name: 'Morning blank', sample_batch_id: 'b-1' },
  { sample_item_id: 's-2', sample_item_name: 'Noon', sample_batch_id: 'b-1' },
  { sample_item_id: 's-3', sample_item_name: 'Other batch', sample_batch_id: 'b-2' }
]

function makeApp({ focused = null, selected = [] } = {}) {
  return reactive({
    data: {
      batch: { focusedId: 'b-1' },
      // No window brushed: every sample is in the scope.
      sample: { list: SAMPLES, inScope: SAMPLES, focused, selected }
    },
    ui: { sampleStrip: useSampleStrip() }
  })
}

const tooltip = {
  mounted: (el, { value }) => (el.dataset.tooltip = value ?? ''),
  updated: (el, { value }) => (el.dataset.tooltip = value ?? '')
}
let wrapper
const mountStrip = (options) => {
  app = makeApp(options)
  wrapper = mount(SampleStrip, { global: { directives: { tooltip } } })
  return wrapper
}
const tab = () => wrapper.find('[data-testid="sample-strip-tab"]')

beforeEach(() => {
  localStorage.clear()
  setActivePinia(createPinia())
})
afterEach(() => wrapper?.unmount())

describe('SampleStrip', () => {
  it("counts the open batch's samples and names the focused one", () => {
    mountStrip({ focused: SAMPLES[1], selected: [SAMPLES[1]] })
    expect(wrapper.find('[data-testid="sample-strip-count"]').text()).toBe('2 samples')
    expect(wrapper.find('[data-testid="sample-strip-focus"]').text()).toBe('Noon')
    expect(tab().attributes('aria-label')).toBe('Open the sample table: 2 samples, Noon')
  })

  it('says how many are selected while none is focused, or that none is', () => {
    mountStrip({ selected: SAMPLES.slice(0, 2) })
    expect(wrapper.find('[data-testid="sample-strip-focus"]').text()).toBe('2 selected')
    wrapper.unmount()

    mountStrip()
    expect(wrapper.find('[data-testid="sample-strip-focus"]').text()).toBe('No sample selected')
  })

  // A window brushed on the scope strip (MAS-1025) hides the samples outside
  // it from the table, and the strip counts what the table shows.
  it('counts the samples inside a window', async () => {
    mountStrip()
    app.data.sample.inScope = [SAMPLES[1]]
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="sample-strip-count"]').text()).toBe('1 sample')
  })

  it('counts one sample in the singular', () => {
    app = makeApp()
    app.data.sample.list = [SAMPLES[0]]
    app.data.sample.inScope = [SAMPLES[0]]
    wrapper = mount(SampleStrip, { global: { directives: { tooltip } } })
    expect(wrapper.find('[data-testid="sample-strip-count"]').text()).toBe('1 sample')
  })

  it('is folded at first: the tab alone, the table not drawn', () => {
    mountStrip()
    expect(tab().attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('.sample-table').exists()).toBe(false)
    expect(wrapper.find('.sample-strip').classes()).not.toContain('expanded')
  })

  it('opens the table in place on a click, and folds it again', async () => {
    mountStrip({ focused: SAMPLES[0], selected: [SAMPLES[0]] })
    await tab().trigger('click')

    expect(app.ui.sampleStrip.expanded).toBe(true)
    expect(tab().attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('#sample-strip-table .sample-table').exists()).toBe(true)
    expect(tab().attributes('aria-controls')).toBe('sample-strip-table')
    expect(wrapper.find('.sample-strip').classes()).toContain('expanded')
    expect(tab().attributes('aria-label')).toBe('Fold the sample table: 2 samples, Morning blank')
    expect(tab().attributes('data-tooltip')).toBe('Fold the sample table')

    await tab().trigger('click')
    expect(app.ui.sampleStrip.expanded).toBe(false)
    expect(wrapper.find('.sample-table').exists()).toBe(false)
    expect(tab().attributes('data-tooltip')).toBe('Open the sample table')
  })

  it('comes back open where it was left open', () => {
    useSampleStrip().expand()
    mountStrip()
    expect(wrapper.find('.sample-table').exists()).toBe(true)
  })
})
