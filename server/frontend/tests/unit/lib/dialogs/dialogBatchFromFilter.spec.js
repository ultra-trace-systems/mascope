import { describe, it, expect, beforeEach, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import PrimeVue from 'primevue/config'

// Create a batch from the finder's filter (docs/dev/sample_filters_and_metadata.md,
// section 4.3): where it goes, what it is called, what it is matched against,
// and how many samples it will copy. Above its threshold the server makes
// nothing until the count it answered with is confirmed.

const mocks = vi.hoisted(() => ({ app: null }))
vi.mock('@/api', () => ({ api: {} }))
vi.mock('@/stores', () => ({ useApp: () => mocks.app }))
vi.mock('@/lib/dialogs/DialogBatchOp/PaneSelectTargets.vue', () => ({
  default: {
    name: 'PaneSelectTargets',
    props: ['selected', 'mode', 'batch', 'workspaceId'],
    emits: ['update:selected'],
    template: '<div />'
  }
}))

import DialogBatchFromFilter from '@/lib/dialogs/DialogBatchFromFilter.vue'

const workspace = (id, overrides = {}) => ({
  workspace_id: id,
  workspace_name: `Workspace ${id}`,
  is_system: false,
  my_role: 'editor',
  ...overrides
})
const dataset = (id, overrides = {}) => ({
  dataset_id: id,
  dataset_name: `Dataset ${id}`,
  dataset_type: 'ANALYSIS',
  locked: 0,
  ...overrides
})
const refusal = (detail) => Object.assign(new Error('refused'), { response: { data: { detail } } })

const Dialog = {
  name: 'Dialog',
  props: ['visible', 'header'],
  template: '<div v-if="visible"><slot /><slot name="footer" /></div>'
}
const Select = {
  name: 'Select',
  props: ['modelValue', 'options', 'labelId', 'loading', 'ariaLabelledby'],
  emits: ['update:modelValue', 'change'],
  template: '<div />'
}

let datasets
beforeEach(() => {
  datasets = { w1: [dataset('d1'), dataset('d2')], w2: [dataset('d3')] }
  mocks.app = reactive({
    auth: { user: { role_id: 200, is_superuser: false } },
    data: {
      finder: {
        total: 80,
        createBatch: vi.fn(() => Promise.resolve({ batch: { sample_batch_id: 'b9' }, count: 80 }))
      },
      workspace: { list: [workspace('w1'), workspace('w2')], focusedId: 'w1' },
      dataset: {
        focusedId: 'd2',
        ofWorkspace: vi.fn((id) => Promise.resolve(datasets[id]))
      }
    }
  })
})

const open = async () => {
  const wrapper = mount(DialogBatchFromFilter, {
    props: { visible: false, 'onUpdate:visible': (visible) => wrapper.setProps({ visible }) },
    global: { plugins: [PrimeVue], stubs: { Dialog, Select }, directives: { tooltip: {} } }
  })
  await wrapper.setProps({ visible: true })
  await flushPromises()
  return wrapper
}
const select = (wrapper, id) =>
  wrapper.findAllComponents(Select).find((s) => s.props('labelId') === `from-filter-${id}`)
const choose = async (wrapper, id, value) => {
  select(wrapper, id).vm.$emit('update:modelValue', value)
  select(wrapper, id).vm.$emit('change')
  await flushPromises()
}
const primary = (wrapper) => wrapper.find('[data-testid="form-dialog-primary"] button')
const name = (wrapper, text) => wrapper.find('#from-filter-name').setValue(text)
const targets = (wrapper) => wrapper.findComponent({ name: 'PaneSelectTargets' })
const reason = (wrapper) =>
  wrapper.findComponent({ name: 'BaseFormDialog' }).props('disabledReason')
const said = (wrapper, id) => wrapper.find(`[data-testid="from-filter-${id}"]`)
const submit = async (wrapper) => {
  await primary(wrapper).trigger('click')
  await flushPromises()
}

describe('where the batch goes', () => {
  it('starts on the open workspace and dataset', async () => {
    const wrapper = await open()
    expect(select(wrapper, 'workspace').props('modelValue')).toBe('w1')
    expect(mocks.app.data.dataset.ofWorkspace).toHaveBeenCalledWith('w1')
    expect(select(wrapper, 'dataset').props('modelValue')).toBe('d2')
  })

  // A label's `for` does not name PrimeVue's select, which is no form field.
  it('names its two selects', async () => {
    const wrapper = await open()
    const named = (id) => wrapper.find(`[id="${select(wrapper, id).props('ariaLabelledby')}"]`)
    expect(named('workspace').text()).toBe('Workspace')
    expect(named('dataset').text()).toBe('Dataset')
  })

  it('offers the workspaces the person can edit, and no instrument', async () => {
    mocks.app.data.workspace.list = [
      workspace('w1'),
      workspace('w3', { my_role: 'guest' }),
      workspace('sys', { is_system: true })
    ]
    const wrapper = await open()
    expect(
      select(wrapper, 'workspace')
        .props('options')
        .map((w) => w.workspace_id)
    ).toEqual(['w1'])
  })

  it('offers the datasets a batch can be put in', async () => {
    datasets.w1 = [
      dataset('d1'),
      dataset('locked', { locked: 1 }),
      dataset('acq', { dataset_type: 'ACQUISITION' })
    ]
    const wrapper = await open()
    expect(
      select(wrapper, 'dataset')
        .props('options')
        .map((d) => d.dataset_id)
    ).toEqual(['d1'])
    // The one there is needs no choosing.
    expect(select(wrapper, 'dataset').props('modelValue')).toBe('d1')
  })

  it('takes the only workspace there is, and asks where there are several', async () => {
    mocks.app.data.workspace.focusedId = 'sys'
    let wrapper = await open()
    expect(select(wrapper, 'workspace').props('modelValue')).toBeNull()
    expect(mocks.app.data.dataset.ofWorkspace).not.toHaveBeenCalled()
    expect(reason(wrapper)).toBe('Choose a workspace first')

    mocks.app.data.workspace.list = [workspace('w2')]
    wrapper = await open()
    expect(select(wrapper, 'workspace').props('modelValue')).toBe('w2')
  })

  it("reads another workspace's datasets when one is chosen", async () => {
    datasets.w1 = [dataset('d1'), dataset('d4')]
    mocks.app.data.dataset.focusedId = 'd3'
    datasets.w2 = [dataset('d5'), dataset('d6')]
    const wrapper = await open()
    await choose(wrapper, 'dataset', 'd1')

    await choose(wrapper, 'workspace', 'w2')

    expect(
      select(wrapper, 'dataset')
        .props('options')
        .map((d) => d.dataset_id)
    ).toEqual(['d5', 'd6'])
    expect(select(wrapper, 'dataset').props('modelValue')).toBeNull()
    expect(reason(wrapper)).toBe('Choose a dataset first')
    expect(targets(wrapper).props('workspaceId')).toBe('w2')
  })

  it.each(['resolve', 'reject'])('keeps the last workspace past a late %s', async (late) => {
    const answers = {}
    mocks.app.data.dataset.ofWorkspace = vi.fn(
      (id) => new Promise((resolve, reject) => (answers[id] = { resolve, reject }))
    )
    const wrapper = await open()
    await choose(wrapper, 'workspace', 'w2')
    expect(select(wrapper, 'dataset').props('loading')).toBe(true)

    answers.w2.resolve([dataset('d3')])
    await flushPromises()
    expect(select(wrapper, 'dataset').props('loading')).toBe(false)
    answers.w1[late](late === 'resolve' ? [dataset('d1')] : new Error('late'))
    await flushPromises()

    expect(
      select(wrapper, 'dataset')
        .props('options')
        .map((d) => d.dataset_id)
    ).toEqual(['d3'])
    expect(said(wrapper, 'error').exists()).toBe(false)
  })

  it('says when the workspace has no dataset for it, or they did not load', async () => {
    datasets.w1 = [dataset('locked', { locked: 1 })]
    let wrapper = await open()
    expect(said(wrapper, 'no-datasets').exists()).toBe(true)

    mocks.app.data.dataset.ofWorkspace.mockRejectedValue({})
    wrapper = await open()
    expect(said(wrapper, 'no-datasets').exists()).toBe(false)
    expect(said(wrapper, 'error').text()).toBe('Could not load the datasets of the workspace.')
  })
})

describe('creating it', () => {
  it('says how many samples first, and sends what was filled in', async () => {
    const wrapper = await open()
    expect(said(wrapper, 'count').text()).toBe('80 samples')
    expect(reason(wrapper)).toBe('Name the batch first')
    expect(primary(wrapper).element.disabled).toBe(true)

    await name(wrapper, '   ')
    expect(reason(wrapper)).toBe('Name the batch first')
    await name(wrapper, '  Night  ')
    await wrapper.find('#from-filter-desc').setValue('All of it')
    targets(wrapper).vm.$emit('update:selected', [
      { target_collection_id: 'c1', workspace_id: null }
    ])
    await flushPromises()
    expect(reason(wrapper)).toBeNull()
    await submit(wrapper)

    expect(mocks.app.data.finder.createBatch).toHaveBeenCalledWith({
      dataset_id: 'd2',
      sample_batch_name: 'Night',
      sample_batch_description: 'All of it',
      target_collection_ids: ['c1']
    })
    expect(wrapper.emitted('created')).toEqual([
      [{ batch: { sample_batch_id: 'b9' }, count: 80, workspace_id: 'w1' }]
    ])
    expect(wrapper.props('visible')).toBe(false)
  })

  it('drops the collections of a workspace it leaves, and keeps the global ones', async () => {
    const wrapper = await open()
    targets(wrapper).vm.$emit('update:selected', [
      { target_collection_id: 'global', workspace_id: null },
      { target_collection_id: 'w1s', workspace_id: 'w1' }
    ])
    await choose(wrapper, 'workspace', 'w2')
    expect(
      targets(wrapper)
        .props('selected')
        .map((c) => c.target_collection_id)
    ).toEqual(['global'])
  })

  it('asks for the count the server answered with, and confirms up to it', async () => {
    const wrapper = await open()
    await name(wrapper, 'Night')
    mocks.app.data.finder.createBatch.mockRejectedValueOnce(
      refusal({ code: 'confirmation_required', count: 1204 })
    )
    await submit(wrapper)

    expect(wrapper.props('visible')).toBe(true)
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(said(wrapper, 'confirm').text()).toContain('The filter finds 1,204 samples.')
    expect(said(wrapper, 'count').text()).toBe('1,204 samples')
    expect(said(wrapper, 'error').exists()).toBe(false)
    expect(primary(wrapper).text()).toBe('Create with 1,204 samples')

    await submit(wrapper)
    expect(mocks.app.data.finder.createBatch.mock.calls[1][0]).toMatchObject({
      sample_batch_name: 'Night',
      confirm_above: 1204
    })
    expect(wrapper.props('visible')).toBe(false)
  })

  it('brings what it has to say into view', async () => {
    const wrapper = await open()
    await name(wrapper, 'Night')
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(() => {})
    mocks.app.data.finder.createBatch.mockRejectedValueOnce({})
    await submit(wrapper)
    expect(scroll).toHaveBeenCalledWith({ block: 'nearest' })
    scroll.mockRestore()
  })

  it('stays open on a failure and says it, and can be sent again', async () => {
    const wrapper = await open()
    await name(wrapper, 'Night')
    mocks.app.data.finder.createBatch.mockRejectedValueOnce({})
    await submit(wrapper)
    expect(wrapper.props('visible')).toBe(true)
    expect(said(wrapper, 'error').text()).toBe('Could not create the batch.')

    await submit(wrapper)
    expect(wrapper.props('visible')).toBe(false)
  })

  it('sends it once, however often it is clicked', async () => {
    const wrapper = await open()
    await name(wrapper, 'Night')
    let made
    mocks.app.data.finder.createBatch.mockReturnValue(new Promise((resolve) => (made = resolve)))
    await primary(wrapper).trigger('click')
    expect(reason(wrapper)).toBe('Creating the batch')
    expect(primary(wrapper).element.disabled).toBe(true)
    made({})
    await flushPromises()
    expect(wrapper.props('visible')).toBe(false)
  })

  it('starts empty each time it opens', async () => {
    const wrapper = await open()
    await name(wrapper, 'Night')
    await wrapper.find('#from-filter-desc').setValue('All of it')
    targets(wrapper).vm.$emit('update:selected', [
      { target_collection_id: 'c1', workspace_id: null }
    ])
    mocks.app.data.finder.createBatch.mockRejectedValueOnce(
      refusal({ code: 'confirmation_required', count: 1204 })
    )
    await submit(wrapper)
    mocks.app.data.finder.createBatch.mockRejectedValueOnce({})
    await submit(wrapper)

    await wrapper.setProps({ visible: false })
    await wrapper.setProps({ visible: true })
    await flushPromises()

    expect(wrapper.find('#from-filter-name').element.value).toBe('')
    expect(wrapper.find('#from-filter-desc').element.value).toBe('')
    expect(targets(wrapper).props('selected')).toEqual([])
    expect(said(wrapper, 'confirm').exists()).toBe(false)
    expect(said(wrapper, 'error').exists()).toBe(false)
    expect(said(wrapper, 'count').text()).toBe('80 samples')
  })
})
