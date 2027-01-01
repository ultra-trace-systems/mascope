import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick } from 'vue'
import { shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import PrimeVue from 'primevue/config'
import ToastService from 'primevue/toastservice'

// What App itself mounts, whichever screen shows: the two notices that offer a
// reload, and the cover over the page while the server cannot be reached.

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

import { api } from '@/api'
import App from '@/App.vue'
import BaseStaleBanner from '@/lib/base/BaseStaleBanner.vue'
import BaseUpdateBanner from '@/lib/base/BaseUpdateBanner.vue'

describe('App', () => {
  let wrapper

  const mountApp = () => {
    wrapper = shallowMount(App, {
      attachTo: document.body,
      global: { plugins: [PrimeVue, ToastService] }
    })
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    api.connected.value = true
  })

  afterEach(() => {
    wrapper.unmount()
    document.body.innerHTML = ''
  })

  it('mounts the notices that offer a reload', () => {
    mountApp()

    expect(wrapper.findComponent(BaseStaleBanner).exists()).toBe(true)
    expect(wrapper.findComponent(BaseUpdateBanner).exists()).toBe(true)
  })

  it('covers the page while disconnected, and uncovers it on the reconnect', async () => {
    mountApp()
    const before = document.body.innerHTML
    expect(wrapper.find('.connection-overlay').exists()).toBe(false)

    api.connected.value = false
    await nextTick()
    expect(wrapper.find('.connection-overlay').exists()).toBe(true)
    expect(wrapper.find('.connection-message').exists()).toBe(true)

    // At once, and with nothing left in the page that could still cover it
    api.connected.value = true
    await nextTick()
    expect(wrapper.find('.connection-overlay').exists()).toBe(false)
    expect(document.body.innerHTML).toBe(before)
  })

  it('takes the keyboard from the field in use when the connection drops', async () => {
    mountApp()
    const field = document.body.appendChild(document.createElement('input'))
    field.focus()
    expect(document.activeElement).toBe(field)

    api.connected.value = false
    await nextTick()

    expect(document.activeElement).not.toBe(field)
  })
})
