import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

// Add what the finder's filter finds to the open batch. The batch takes the
// filter as its recipe, so the dialog says what becomes of the one it has.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))

import DialogBatchAddFiltered from '@/lib/dialogs/DialogBatchAddFiltered.vue'

const Dialog = {
  props: ['visible', 'header'],
  template: '<div v-if="visible"><slot /><slot name="footer" /></div>'
}
const BATCH = { sample_batch_id: 'b1', sample_batch_name: 'Night', source_filter: null }
const recipe = (filter) => ({ ...BATCH, source_filter: { filter } })

beforeEach(() => {
  mocks.app = reactive({
    data: {
      finder: {
        filter: { v: 1, polarity: ['+'] },
        total: 81,
        addToBatch: vi.fn(() => Promise.resolve())
      },
      instrument: { list: [] },
      ionization: { mode: { list: [] } }
    }
  })
})

const open = async (batch = BATCH) => {
  const wrapper = mount(DialogBatchAddFiltered, {
    props: {
      batch,
      visible: true,
      'onUpdate:visible': (visible) => wrapper.setProps({ visible })
    },
    global: { plugins: [PrimeVue], stubs: { Dialog }, directives: { tooltip: {} } }
  })
  return wrapper
}
const replaces = (wrapper) => wrapper.find('[data-testid="add-filtered-replaces"]')
const submit = async (wrapper) => {
  await wrapper.find('[data-testid="form-dialog-primary"] button').trigger('click')
  await flushPromises()
}

describe('adding to the open batch', () => {
  it('says how many samples go where, and adds them', async () => {
    const wrapper = await open()
    expect(wrapper.find('p').text()).toContain('Adds the 81 samples this filter finds to Night.')

    await submit(wrapper)

    expect(mocks.app.data.finder.addToBatch).toHaveBeenCalledWith(BATCH)
    expect(wrapper.emitted('added')).toEqual([[BATCH]])
    expect(wrapper.props('visible')).toBe(false)
  })

  it('warns where the batch has another filter, and shows the one it loses', async () => {
    const wrapper = await open(recipe({ v: 1, polarity: ['-'] }))
    expect(replaces(wrapper).text()).toContain('The batch has another filter')
    expect(replaces(wrapper).text()).toContain('Negative')
  })

  it('does not where it has none, or this one', async () => {
    expect(replaces(await open()).exists()).toBe(false)
    expect(replaces(await open(recipe({ polarity: ['+'], v: 1 }))).exists()).toBe(false)
  })

  it('stays open on a refusal and says it, until it is opened again', async () => {
    mocks.app.data.finder.addToBatch.mockRejectedValueOnce({})
    const wrapper = await open()
    await submit(wrapper)

    const error = () => wrapper.find('[data-testid="add-filtered-error"]')
    expect(error().text()).toBe('Could not add the samples to the batch.')
    expect(wrapper.emitted('added')).toBeUndefined()
    expect(wrapper.props('visible')).toBe(true)
    // It can be sent again.
    expect(wrapper.find('[data-testid="form-dialog-primary"] button').element.disabled).toBe(false)

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })
    expect(error().exists()).toBe(false)
  })

  it('adds once, however often it is clicked', async () => {
    let done
    mocks.app.data.finder.addToBatch.mockReturnValue(new Promise((resolve) => (done = resolve)))
    const wrapper = await open()
    const primary = () => wrapper.find('[data-testid="form-dialog-primary"] button').element
    expect(primary().disabled).toBe(false)
    await submit(wrapper)
    expect(primary().disabled).toBe(true)
    done()
    await flushPromises()
    expect(wrapper.props('visible')).toBe(false)
  })
})
