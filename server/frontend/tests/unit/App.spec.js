import { describe, it, expect, vi, beforeEach } from 'vitest'
import { shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import PrimeVue from 'primevue/config'
import ToastService from 'primevue/toastservice'

// What App itself mounts, whichever screen shows: the two notices that offer a
// reload are shown by nothing else.

vi.mock('@/api', async () => {
  const { ref } = await import('vue')
  return { api: { connected: ref(true) } }
})
vi.mock('@/stores', () => ({
  useApp: () => ({ auth: { user: null }, ui: { notification: { on: vi.fn(), drawer: false } } })
}))
vi.mock('@/lib/location', () => ({ useLocation: vi.fn() }))
vi.mock('@/lib/tempDownload', () => ({ downloadFromNotification: vi.fn() }))
vi.mock('@/lib/base', () => ({ BaseBrandLogo: {}, BaseLegalFooter: {} }))
vi.mock('@/lib/panes', () => ({
  PaneLogin: {},
  PaneOwnerSignup: {},
  PanePasswordChangeRequired: {},
  PaneMfaEnrollmentRequired: {}
}))
vi.mock('@/lib/runtime', () => ({ runtime: { meta: {}, version: null } }))

import App from '@/App.vue'
import BaseStaleBanner from '@/lib/base/BaseStaleBanner.vue'
import BaseUpdateBanner from '@/lib/base/BaseUpdateBanner.vue'

describe('App', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('mounts the notices that offer a reload', () => {
    const wrapper = shallowMount(App, { global: { plugins: [PrimeVue, ToastService] } })

    expect(wrapper.findComponent(BaseStaleBanner).exists()).toBe(true)
    expect(wrapper.findComponent(BaseUpdateBanner).exists()).toBe(true)
  })
})
