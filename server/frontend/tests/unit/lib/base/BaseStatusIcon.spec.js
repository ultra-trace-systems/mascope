import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import PrimeVue from 'primevue/config'

import BaseStatusIcon from '@/lib/base/BaseStatusIcon.vue'

// A record's status as an icon: a button where the status has an action. The
// real PrimeVue Button, so what reaches the page's <button> is what is read.

const CONFIG = {
  rematch: { type: 'button', icon: 'ph ph-arrows-clockwise', tooltip: 'Refresh' },
  processing: { type: 'spinner', tooltip: 'Computing' }
}

const mountIcon = (props) =>
  mount(BaseStatusIcon, {
    props: { status: 'rematch', config: CONFIG, ...props },
    global: { plugins: [PrimeVue], directives: { tooltip: {} } }
  })

describe('BaseStatusIcon', () => {
  it("runs the status's action from its button", async () => {
    const onAction = vi.fn()
    await mountIcon({ onAction }).get('button').trigger('click')

    expect(onAction).toHaveBeenCalledTimes(1)
  })

  // The sidebar's outline lets a batch's status give way to its name, out of
  // sight: Tab must not stop on it there. Anywhere else it does.
  it('is in the tab order unless told otherwise', () => {
    expect(mountIcon().get('button').attributes('tabindex')).toBeUndefined()
    expect(mountIcon({ tabbable: false }).get('button').attributes('tabindex')).toBe('-1')
  })

  it('draws a status with no action as a spinner', () => {
    const wrapper = mountIcon({ status: 'processing' })

    expect(wrapper.find('button').exists()).toBe(false)
    expect(wrapper.find('.status-spinner').exists()).toBe(true)
  })
})
