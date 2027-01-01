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
const recipe = (filter, excluded = []) => ({ ...BATCH, source_filter: { filter, excluded } })

// What the server has for the batch, where it is ahead of the list's copy.
let now
beforeEach(() => {
  now = null
  mocks.app = reactive({
    data: {
      finder: {
        filter: { v: 1, polarity: ['+'] },
        total: 81,
        addToBatch: vi.fn(() => Promise.resolve())
      },
      batch: { readNow: vi.fn((batch) => Promise.resolve(now ?? batch)) },
      instrument: { list: [] },
      ionization: { mode: { list: [] } }
    }
  })
})

const open = async (batch = BATCH) => {
  const wrapper = mount(DialogBatchAddFiltered, {
    props: {
      batch,
      visible: false,
      'onUpdate:visible': (visible) => wrapper.setProps({ visible })
    },
    global: { plugins: [PrimeVue], stubs: { Dialog }, directives: { tooltip: {} } }
  })
  await wrapper.setProps({ visible: true })
  await flushPromises()
  return wrapper
}
const reopen = async (wrapper) => {
  await wrapper.setProps({ visible: false })
  await wrapper.setProps({ visible: true })
}
const shown = (wrapper, name) => wrapper.find(`[data-testid="add-filtered-${name}"]`)
const replaces = (wrapper) => shown(wrapper, 'replaces')
const submit = async (wrapper) => {
  await wrapper.find('[data-testid="form-dialog-primary"] button').trigger('click')
  await flushPromises()
}

describe('adding to the open batch', () => {
  it('says how many samples go where, and adds them', async () => {
    const wrapper = await open()
    expect(wrapper.find('p').text()).toBe(
      'This filter finds 81 samples. Those not yet in Night are added to it.'
    )
    expect(shown(wrapper, 'left-out').exists()).toBe(false)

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
    const same = await open(recipe({ polarity: ['+'], v: 1 }))
    expect(replaces(same).exists()).toBe(false)
    // Nor is anything left out where nothing was deleted.
    expect(shown(same, 'left-out').exists()).toBe(false)
  })

  // A sample deleted from the batch stays out of it, and the batch list is not
  // told of the deletion.
  it('says that samples deleted from the batch stay out, as the server has it', async () => {
    now = recipe({ v: 1, polarity: ['+'] }, ['key-1'])
    const wrapper = await open(recipe({ v: 1, polarity: ['+'] }))
    expect(mocks.app.data.batch.readNow.mock.calls[0][0].sample_batch_id).toBe('b1')
    expect(shown(wrapper, 'left-out').text()).toContain('deleted from this batch stay out')
    expect(shown(wrapper, 'left-out').text()).toContain('Refresh from its filter')
  })

  it('goes by the filter the server has, to replace and to give back', async () => {
    now = recipe({ v: 1, polarity: ['-'] })
    const wrapper = await open()
    expect(replaces(wrapper).text()).toContain('Negative')
    await submit(wrapper)
    expect(mocks.app.data.finder.addToBatch).toHaveBeenCalledWith(now)
  })

  it('goes by the batch list where the server does not answer', async () => {
    mocks.app.data.batch.readNow.mockRejectedValue(new Error('out of reach'))
    const wrapper = await open(recipe({ v: 1, polarity: ['-'] }, ['key-1']))
    expect(replaces(wrapper).exists()).toBe(true)
    expect(shown(wrapper, 'left-out').exists()).toBe(true)
  })

  it('reads the batch each time it opens, past a late answer of the last', async () => {
    const wrapper = await open()
    const lands = []
    mocks.app.data.batch.readNow.mockImplementation(
      () => new Promise((resolve) => lands.push(resolve))
    )
    await reopen(wrapper)
    await reopen(wrapper)
    lands[1](BATCH)
    lands[0](recipe({ v: 1, polarity: ['-'] }, ['key-1']))
    await flushPromises()
    expect(replaces(wrapper).exists()).toBe(false)
    expect(shown(wrapper, 'left-out').exists()).toBe(false)

    // And what it read last says nothing while it reads again.
    lands.length = 0
    await reopen(wrapper)
    lands[0](recipe({ v: 1, polarity: ['-'] }, ['key-1']))
    await flushPromises()
    expect(replaces(wrapper).exists()).toBe(true)
    await reopen(wrapper)
    expect(replaces(wrapper).exists()).toBe(false)
  })

  it('says when a refused add left the batch with this filter', async () => {
    const wrapper = await open()
    const error = () => shown(wrapper, 'error')
    mocks.app.data.finder.addToBatch.mockRejectedValueOnce({ filterKept: true })
    await submit(wrapper)
    expect(error().text()).toContain('The batch has this filter now')

    // Sent again, it says nothing of the last refusal, and then its own.
    let refuse
    mocks.app.data.finder.addToBatch.mockReturnValueOnce(
      new Promise((resolve, reject) => (refuse = reject))
    )
    await submit(wrapper)
    expect(error().exists()).toBe(false)
    refuse({ filterKept: false })
    await flushPromises()
    expect(error().text()).toBe('Could not add the samples to the batch.')
  })

  // The server's words for it send to a refresh, which would run the filter the
  // batch got back.
  it('says to add again once the samples still being added are in', async () => {
    const wrapper = await open(recipe({ v: 1, polarity: ['-'] }))
    mocks.app.data.finder.addToBatch.mockRejectedValueOnce({
      response: {
        status: 409,
        data: {
          error: 'Refresh it again once that has finished.',
          detail: { code: 'append_running' }
        }
      },
      filterKept: false
    })
    await submit(wrapper)
    expect(shown(wrapper, 'error').text().replace(/\s+/g, ' ')).toBe(
      'Samples are still being added to this batch, so nothing was added now. ' +
        'Click Add samples again once they are in.'
    )

    // The batch has its own filter again, for the next try to replace.
    expect(replaces(wrapper).exists()).toBe(true)
    await submit(wrapper)
    expect(mocks.app.data.finder.addToBatch.mock.calls[1]).toEqual(
      mocks.app.data.finder.addToBatch.mock.calls[0]
    )
  })

  it('says any other refusal in the words of the server', async () => {
    const wrapper = await open()
    mocks.app.data.finder.addToBatch.mockRejectedValueOnce({
      response: { status: 409, data: { error: 'Not this one.', detail: { code: 'no_recipe' } } }
    })
    await submit(wrapper)
    expect(shown(wrapper, 'error').text()).toBe('Not this one.')
  })

  // Its own would go back on a refusal of the second try, and the samples of
  // the first are on their way.
  it('has no filter to give back once the batch kept this one', async () => {
    const wrapper = await open(recipe({ v: 1, polarity: ['-'] }, ['key-1']))
    mocks.app.data.finder.addToBatch.mockRejectedValueOnce({ filterKept: true })
    await submit(wrapper)
    expect(replaces(wrapper).exists()).toBe(false)
    expect(shown(wrapper, 'left-out').exists()).toBe(true)

    await submit(wrapper)
    expect(mocks.app.data.finder.addToBatch).toHaveBeenLastCalledWith({
      ...BATCH,
      source_filter: { filter: null, excluded: ['key-1'] }
    })
  })

  it('stays open on a refusal and says it, until it is opened again', async () => {
    mocks.app.data.finder.addToBatch.mockRejectedValueOnce({})
    const wrapper = await open()
    await submit(wrapper)

    const error = () => shown(wrapper, 'error')
    expect(error().text()).toBe('Could not add the samples to the batch.')
    expect(wrapper.emitted('added')).toBeUndefined()
    expect(wrapper.props('visible')).toBe(true)
    // It can be sent again.
    expect(wrapper.find('[data-testid="form-dialog-primary"] button').element.disabled).toBe(false)

    await reopen(wrapper)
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
