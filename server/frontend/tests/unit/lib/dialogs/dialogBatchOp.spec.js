import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

import PrimeVue from 'primevue/config'

// The batch dialog's chemistry context (step 3.6): a batch names the context
// its samples were drawn from, which a peak assignment run on Auto takes
// before its dataset's. Pinned: the dialog opens on the stored one, a change
// to it alone is a change worth saving, and the save sends it.

const batch = vi.hoisted(() => ({ create: vi.fn(), update: vi.fn() }))

vi.mock('@/api', () => ({
  api: { http: { get: vi.fn(() => Promise.resolve({ target_collections: [] })) } }
}))
vi.mock('@/stores', () => ({
  useApp: () => ({
    data: {
      batch: { focused: null, ...batch },
      dataset: { focusedId: 'ds-1' },
      target: { collection: { list: [] } }
    },
    ui: { help: { set: () => {} } }
  })
}))
vi.mock('@/lib/dialogs/ChemistryContextSelect.vue', () => ({
  default: {
    name: 'ChemistryContextSelect',
    props: ['modelValue', 'id', 'owner', 'disabled'],
    emits: ['update:modelValue'],
    template: '<div />'
  }
}))
vi.mock('@/lib/dialogs/DialogBatchOp/PaneSelectTargets.vue', () => ({
  default: { name: 'PaneSelectTargets', template: '<div />' }
}))

const DialogBatchOp = (await import('@/lib/dialogs/DialogBatchOp/DialogBatchOp.vue')).default

const PASSTHROUGH = [
  'Dialog',
  'FloatLabel',
  'InputText',
  'TextArea',
  'Textarea',
  'Button',
  'Panel',
  'Tabs',
  'TabList',
  'Tab',
  'TabPanels',
  'TabPanel'
]
const stubs = Object.fromEntries(
  PASSTHROUGH.map((name) => [
    name,
    {
      name,
      props: ['modelValue', 'visible', 'label', 'disabled', 'value'],
      emits: ['update:modelValue', 'update:visible', 'click'],
      template: '<div @click="$emit(\'click\')"><slot /><slot name="footer" /></div>'
    }
  ])
)

const BATCH = {
  sample_batch_id: 'sb-1',
  sample_batch_name: 'Chamber run',
  sample_batch_description: '',
  sample_batch_type: 'ANALYSIS',
  polarity: '+-',
  chemistry_context: 'chamber',
  sample_batch_utc_created: '2026-11-16T00:00:00Z'
}

async function open(action, props = {}) {
  const wrapper = mount(DialogBatchOp, {
    // Bound as the app binds it, with v-model: the dialog clears its action
    // before it reads it, and only a bound model keeps the value until the
    // parent's update lands.
    props: { action: null, 'onUpdate:action': () => {}, ...props },
    global: { plugins: [PrimeVue], stubs }
  })
  await wrapper.setProps({ action })
  await flushPromises()
  return wrapper
}

const contextSelect = (wrapper) => wrapper.findComponent({ name: 'ChemistryContextSelect' })
// The footer's primary: Create on a new batch, Save on an edit.
const saveButton = (wrapper) =>
  wrapper
    .findAllComponents({ name: 'Button' })
    .find((c) => ['Create', 'Save'].includes(c.props('label')))

describe('DialogBatchOp chemistry context', () => {
  beforeEach(() => {
    batch.create.mockReset()
    batch.update.mockReset().mockResolvedValue({})
  })

  it('opens on the context the batch names, and saves a change to it alone', async () => {
    const wrapper = await open('update', { batch: BATCH })

    expect(contextSelect(wrapper).props('modelValue')).toBe('chamber')
    expect(saveButton(wrapper).props('disabled')).toBe(true)

    await contextSelect(wrapper).vm.$emit('update:modelValue', 'ambient-air')
    expect(saveButton(wrapper).props('disabled')).toBe(false)
    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(batch.update).toHaveBeenCalledWith(
      expect.objectContaining({ sample_batch_id: 'sb-1', chemistry_context: 'ambient-air' })
    )
  })

  it('creates a batch with the context it names, none by default', async () => {
    const wrapper = await open('create')
    expect(contextSelect(wrapper).props('modelValue')).toBe(null)
    await wrapper
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'New batch')
    await contextSelect(wrapper).vm.$emit('update:modelValue', 'chamber')
    await saveButton(wrapper).trigger('click')
    await flushPromises()

    expect(batch.create).toHaveBeenCalledWith(
      expect.objectContaining({ sample_batch_name: 'New batch', chemistry_context: 'chamber' })
    )
  })
})

// One dialog grammar (MAS-156): a BaseFormDialog whose primary verb names the
// action, with no Panel box around the fields, and a Targets tab only where
// the action sets the batch's collections.
describe('DialogBatchOp grammar', () => {
  const formDialog = (wrapper) => wrapper.findComponent({ name: 'BaseFormDialog' })
  const panels = (wrapper) =>
    wrapper.findAllComponents({ name: 'TabPanel' }).map((panel) => panel.props('value'))
  const hasTabList = (wrapper) => wrapper.findComponent({ name: 'TabList' }).exists()
  const shownTab = (wrapper) => wrapper.findComponent({ name: 'Tabs' }).props('value')

  beforeEach(() => {
    batch.update.mockReset().mockResolvedValue({})
  })

  it('creates with Create and saves an edit with Save', async () => {
    expect(formDialog(await open('create')).props('verb')).toBe('Create')
    expect(formDialog(await open('update', { batch: BATCH })).props('verb')).toBe('Save')
    expect(formDialog(await open('update_targets', { batch: BATCH })).props('verb')).toBe('Save')
  })

  it('names the action and the batch as it was opened in the header', async () => {
    expect(formDialog(await open('create')).props('header')).toBe('Create batch')

    const wrapper = await open('update', { batch: BATCH })
    expect(formDialog(wrapper).props('header')).toBe('Edit batch "Chamber run"')
    await wrapper
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'Chamber run 2')
    expect(formDialog(wrapper).props('header')).toBe('Edit batch "Chamber run"')

    expect(formDialog(await open('update_targets', { batch: BATCH })).props('header')).toBe(
      'Edit collections of batch "Chamber run"'
    )
  })

  it('draws the fields without a Panel box', async () => {
    const wrapper = await open('create')
    expect(wrapper.findComponent({ name: 'Panel' }).exists()).toBe(false)
  })

  it('offers both tabs when creating', async () => {
    const wrapper = await open('create')
    expect(hasTabList(wrapper)).toBe(true)
    expect(panels(wrapper)).toEqual(['info', 'targets'])
    expect(shownTab(wrapper)).toBe('info')
  })

  it('shows the info alone when editing the batch', async () => {
    const wrapper = await open('update', { batch: BATCH })
    expect(hasTabList(wrapper)).toBe(false)
    expect(panels(wrapper)).toEqual(['info'])
    expect(shownTab(wrapper)).toBe('info')
  })

  it('shows the collections alone when editing them', async () => {
    const wrapper = await open('update_targets', { batch: BATCH })
    expect(hasTabList(wrapper)).toBe(false)
    expect(panels(wrapper)).toContain('targets')
    expect(shownTab(wrapper)).toBe('targets')
  })

  it('says why the primary waits', async () => {
    const created = await open('create')
    expect(formDialog(created).props('disabled')).toBe(true)
    expect(formDialog(created).props('disabledReason')).toBe('Name the batch first')

    const edited = await open('update', { batch: BATCH })
    expect(formDialog(edited).props('disabledReason')).toBe('Nothing has changed yet')
    await edited.findAllComponents({ name: 'InputText' })[0].vm.$emit('update:modelValue', '')
    expect(formDialog(edited).props('disabledReason')).toBe('Name the batch first')
    await edited
      .findAllComponents({ name: 'InputText' })[0]
      .vm.$emit('update:modelValue', 'Renamed')
    expect(formDialog(edited).props('disabled')).toBe(false)
    expect(formDialog(edited).props('disabledReason')).toBe(null)

    const targets = await open('update_targets', { batch: BATCH })
    expect(formDialog(targets).props('disabledReason')).toBe('Nothing has changed yet')
    await targets
      .findComponent({ name: 'PaneSelectTargets' })
      .vm.$emit('update:selected', [{ target_collection_id: 'tc-1' }])
    expect(formDialog(targets).props('disabled')).toBe(false)
    expect(formDialog(targets).props('disabledReason')).toBe(null)
  })
})
