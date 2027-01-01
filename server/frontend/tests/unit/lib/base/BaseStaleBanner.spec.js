import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import PrimeVue from 'primevue/config'

// The notice left by a reconnect that held the page reload back. Its one way
// out is the reload, which the user starts.

vi.mock('@/api', async () => {
  const { ref } = await import('vue')
  return { api: { connected: ref(true) } }
})
vi.mock('@/lib/runtime', () => ({ runtime: { meta: {}, version: null } }))

import { api } from '@/api'
import BaseStaleBanner from '@/lib/base/BaseStaleBanner.vue'
import { useStale } from '@/lib/stale'

const mountBanner = (flagged) => {
  const pinia = createPinia()
  setActivePinia(pinia)
  if (flagged) useStale().flag()
  return mount(BaseStaleBanner, {
    global: { plugins: [pinia, PrimeVue], directives: { ripple: {} } }
  })
}

describe('BaseStaleBanner', () => {
  let reload

  beforeEach(() => {
    api.connected.value = true
    reload = vi.spyOn(window.location, 'reload').mockImplementation(() => {})
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }))
  })

  afterEach(() => {
    reload.mockRestore()
    vi.unstubAllGlobals()
  })

  it('shows nothing while the page is up to date', () => {
    expect(mountBanner(false).find('.stale-banner').exists()).toBe(false)
  })

  it('says the page may be out of date, and offers nothing but the reload', () => {
    const wrapper = mountBanner(true)

    expect(wrapper.text()).toContain('Reconnected. What you see may be out of date.')
    expect(wrapper.findAll('button').map((button) => button.text())).toEqual(['Reload'])
  })

  it('steps aside while the connection is down again, and comes back with it', async () => {
    const wrapper = mountBanner(true)

    api.connected.value = false
    await nextTick()
    expect(wrapper.find('.stale-banner').exists()).toBe(false)

    api.connected.value = true
    await nextTick()
    expect(wrapper.find('.stale-banner').exists()).toBe(true)
  })

  it('reloads the page on Reload, and not before', async () => {
    const wrapper = mountBanner(true)
    expect(reload).not.toHaveBeenCalled()

    await wrapper.get('button').trigger('click')

    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
  })
})
