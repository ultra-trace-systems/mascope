import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'
import SelectButton from 'primevue/selectbutton'
import ToggleSwitch from 'primevue/toggleswitch'

import ToolbarIntensityScale from '@/lib/toolbars/ToolbarIntensityScale.vue'

const mountToolbar = (sumOffered) =>
  mount(ToolbarIntensityScale, {
    props: { modelValue: { mode: 'average', max: null, log: false }, sumOffered },
    global: { plugins: [PrimeVue], directives: { tooltip: {} } }
  })

describe('ToolbarIntensityScale', () => {
  it('has the average and sum switch where the chart offers Sum', () => {
    const wrapper = mountToolbar(true)
    expect(wrapper.findComponent(SelectButton).text()).toBe('averagesum')
  })

  it('has no such switch where it does not, and keeps the log scale', () => {
    const wrapper = mountToolbar(false)
    expect(wrapper.findComponent(SelectButton).exists()).toBe(false)
    expect(wrapper.findComponent(ToggleSwitch).exists()).toBe(true)
  })
})
