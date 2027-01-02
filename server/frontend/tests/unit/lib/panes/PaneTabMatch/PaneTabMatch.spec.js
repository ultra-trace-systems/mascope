import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'

// The Match tab's spectra and time series share one intensity scale. Whether it
// has a Sum mode is the selected sample's to say: a TOF is served a unit for the
// summed spectrum, an Orbitrap none.

const { app } = vi.hoisted(() => ({ app: {} }))

vi.mock('@/stores', async () => {
  const { reactive } = await import('vue')
  Object.assign(
    app,
    reactive({
      data: {
        sample: { selected: [] },
        match: { visualized: { ion: null, isotopes: [] }, params: { uiCategory: () => 0 } }
      }
    })
  )
  return { useApp: () => app }
})
vi.mock('@/lib/base', () => ({ BaseMatchTag: true }))
vi.mock('@/lib/toolbars', () => ({ ToolbarMatchRating: true }))
vi.mock('@/lib/panes/PaneTabMatch/SidebarMatchParams.vue', () => ({
  default: { template: '<i />' }
}))
vi.mock('@/lib/panes/PaneTabMatch/MatchIsotopeTable.vue', () => ({
  default: { template: '<i />' }
}))
vi.mock('@/lib/charts', () => ({
  ChartMatchSpectra: {
    name: 'ChartMatchSpectra',
    props: ['modelValue', 'sidebarOpen'],
    template: '<i />'
  },
  ChartMatchTimeseries: {
    name: 'ChartMatchTimeseries',
    props: ['modelValue', 'sumOffered'],
    emits: ['update:modelValue'],
    template: '<i />'
  }
}))

const { default: PaneTabMatch } = await import('@/lib/panes/PaneTabMatch/PaneTabMatch.vue')

const TOF = { sample_item_id: 't', intensity_units: { spectrum_sum: 'ions' } }
const ORBI = { sample_item_id: 'o', intensity_units: { spectrum_sum: null } }

const mountPane = () =>
  mount(PaneTabMatch, {
    global: {
      stubs: {
        Splitter: { template: '<div><slot /></div>' },
        SplitterPanel: { template: '<div><slot /></div>' }
      }
    }
  })
const spectra = (wrapper) => wrapper.findComponent({ name: 'ChartMatchSpectra' })
const timeseries = (wrapper) => wrapper.findComponent({ name: 'ChartMatchTimeseries' })

describe('PaneTabMatch intensity scale', () => {
  it.each([
    ['a TOF', TOF, true],
    ['an Orbitrap', ORBI, false]
  ])('offers Sum by the selected sample: %s', (_, sample, offered) => {
    app.data.sample.selected = [sample]
    expect(timeseries(mountPane()).props('sumOffered')).toBe(offered)
  })

  it('takes both charts back to the average when an Orbitrap sample is selected', async () => {
    app.data.sample.selected = [TOF]
    const wrapper = mountPane()
    timeseries(wrapper).vm.$emit('update:modelValue', { mode: 'sum', max: null, log: true })
    await nextTick()
    expect(spectra(wrapper).props('modelValue').mode).toBe('sum')

    app.data.sample.selected = [ORBI]
    await nextTick()
    expect(spectra(wrapper).props('modelValue').mode).toBe('average')
    expect(timeseries(wrapper).props('modelValue').mode).toBe('average')
  })
})
