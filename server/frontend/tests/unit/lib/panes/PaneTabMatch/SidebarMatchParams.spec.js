import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia, disposePinia } from 'pinia'

// The match parameters' drawer covers the dashboard's left column, whose width
// it takes from the split store, the real one here.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/base', () => ({ BaseParamField: true }))
vi.mock('primevue/useconfirm', () => ({ useConfirm: () => ({}) }))

import SidebarMatchParams from '@/lib/panes/PaneTabMatch/SidebarMatchParams.vue'
import { useSplit } from '@/stores/ui/split'

let pinia
beforeEach(() => {
  localStorage.clear()
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => disposePinia(pinia))

describe('the match parameters drawer', () => {
  it("is as wide as the dashboard's left column", () => {
    localStorage.setItem('mascope-dashboard-split', '[30,70]')
    mocks.app = {
      data: {
        match: { visualized: { ion: { target_ion_formula: 'CH3O-' }, instrument: 'I' }, params: {} }
      },
      ui: { split: useSplit(), help: { set: () => {}, directive: () => ({}), right: () => ({}) } }
    }
    const wrapper = shallowMount(SidebarMatchParams, { global: { directives: { tooltip: {} } } })
    expect(wrapper.findComponent({ name: 'Drawer' }).attributes('style')).toBe('width: 30vw;')
  })
})
