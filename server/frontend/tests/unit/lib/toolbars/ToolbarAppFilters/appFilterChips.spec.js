import { describe, it, expect, afterEach, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { computed, inject } from 'vue'

// The filter chips at the top bar's right. The target collection's chip names
// the ions selected for the Batch tab's chart: the Targets view's, so it is
// drawn without peak assignment only. With it on, a collection is focused only
// by Open match (MAS-713), and the chip would read "0 ions selected".

const flags = vi.hoisted(() => ({ peakAssignment: false }))
vi.mock('@/lib/features', () => ({
  get peakAssignmentEnabled() {
    return flags.peakAssignment
  }
}))
const chip = (name) => ({
  default: {
    name,
    setup() {
      inject('register-filter')({ clear: () => {}, active: computed(() => false) })
    },
    template: `<span class="${name}" />`
  }
})
vi.mock('@/lib/toolbars/ToolbarAppFilters/FilterSample.vue', () => chip('FilterSample'))
vi.mock('@/lib/toolbars/ToolbarAppFilters/FilterTarget.vue', () => chip('FilterTarget'))
vi.mock('@/lib/toolbars/ToolbarAppFilters/FilterMechanism.vue', () => chip('FilterMechanism'))
vi.mock('@/lib/toolbars/ToolbarAppFilters/FilterBatchPeak.vue', () => chip('FilterBatchPeak'))

const { default: AppFilterChips } =
  await import('@/lib/toolbars/ToolbarAppFilters/AppFilterChips.vue')

let wrapper
afterEach(() => wrapper?.unmount())

describe('AppFilterChips', () => {
  it('draws the target collection chip without peak assignment', () => {
    flags.peakAssignment = false
    wrapper = mount(AppFilterChips, { global: { directives: { tooltip: {} } } })
    expect(wrapper.find('.FilterTarget').exists()).toBe(true)
    expect(wrapper.find('.FilterBatchPeak').exists()).toBe(true)
  })

  it('draws none with peak assignment on', () => {
    flags.peakAssignment = true
    wrapper = mount(AppFilterChips, { global: { directives: { tooltip: {} } } })
    expect(wrapper.find('.FilterTarget').exists()).toBe(false)
    expect(wrapper.find('.FilterSample').exists()).toBe(true)
    expect(wrapper.find('.FilterBatchPeak').exists()).toBe(true)
  })
})
