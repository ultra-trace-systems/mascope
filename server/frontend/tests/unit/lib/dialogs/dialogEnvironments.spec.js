import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// The Environments dialog reads the registry each time it opens, so an
// environment another editor added since shows, and closes the pane's form
// when it closes.

const store = vi.hoisted(() => ({ value: null }))
const resetForm = vi.hoisted(() => vi.fn())
vi.mock('@/stores/data/modules/environment', () => ({ useEnvironment: () => store.value }))
vi.mock('@/lib/panes/PaneEnvironments.vue', () => ({
  default: {
    name: 'PaneEnvironments',
    setup(_, { expose }) {
      expose({ resetForm })
    },
    template: '<div class="pane" />'
  }
}))

import DialogEnvironments from '@/lib/dialogs/DialogEnvironments.vue'

const STUBS = {
  Dialog: {
    props: ['visible', 'header'],
    template: '<div v-if="visible" class="dialog"><h2>{{ header }}</h2><slot /></div>'
  },
  Button: { props: ['label'], template: '<button>{{ label }}</button>' }
}

beforeEach(() => {
  store.value = { load: vi.fn() }
  resetForm.mockReset()
})

describe('DialogEnvironments', () => {
  it('reads the registry when it opens, and closes the form when it closes', async () => {
    const wrapper = mount(DialogEnvironments, {
      props: { visible: false },
      global: { stubs: STUBS }
    })
    expect(store.value.load).not.toHaveBeenCalled()

    await wrapper.setProps({ visible: true })
    await flushPromises()
    expect(store.value.load).toHaveBeenCalledWith('dialog')
    expect(wrapper.find('h2').text()).toBe('Environments')
    expect(wrapper.find('.pane').exists()).toBe(true)

    await wrapper.setProps({ visible: false })
    await flushPromises()
    expect(resetForm).toHaveBeenCalled()
  })
})
